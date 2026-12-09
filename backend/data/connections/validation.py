from __future__ import annotations

from contextlib import closing
import time
from pathlib import Path
from typing import Literal
from urllib.parse import quote, quote_plus

from dbagent.agents.dbtools import connect_duckdb_readonly, connect_sqlite_readonly

ConnectionEngine = Literal["sqlite", "duckdb", "postgres", "mysql"]
PostgresSslMode = Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"]

SQLITE_SUFFIXES = {".sqlite", ".sqlite3", ".db"}
DUCKDB_SUFFIXES = {".duckdb", ".db"}
POSTGRES_SSLMODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
# Session settings that make an agent's Postgres connection read-only with a query timeout.
POSTGRES_READ_ONLY_OPTIONS = "-c default_transaction_read_only=on -c statement_timeout=60000"


def normalize_local_path(path: str) -> Path:
    candidate = Path(path.strip()).expanduser()
    if not candidate.is_absolute():
        raise ValueError("path must be an absolute file path")
    return candidate.resolve()


def validate_local_database(engine: ConnectionEngine, path: str) -> tuple[bool, str, Path | None]:
    if engine in {"postgres", "mysql"}:
        return False, f"{engine} connections use host, port, database, username, and password", None

    try:
        db_path = normalize_local_path(path)
    except ValueError as exc:
        return False, str(exc), None

    if not db_path.exists():
        return False, f"File not found: {db_path}", db_path
    if not db_path.is_file():
        return False, f"Path is not a file: {db_path}", db_path

    suffix = db_path.suffix.lower()
    if engine == "sqlite" and suffix not in SQLITE_SUFFIXES:
        return False, "SQLite files must use .sqlite, .sqlite3, or .db", db_path
    if engine == "duckdb" and suffix not in DUCKDB_SUFFIXES:
        return False, "DuckDB files must use .duckdb or .db", db_path

    # Both engines accept ".db", so check the file header. DuckDB could otherwise open a
    # SQLite file only by downloading its sqlite extension at runtime, which fails offline.
    detected = detect_local_file_engine(db_path)
    if detected and detected != engine:
        label = {"sqlite": "SQLite", "duckdb": "DuckDB"}[detected]
        return False, f"This is a {label} database file. Choose {label} as the engine instead.", db_path

    try:
        if engine == "sqlite":
            _test_sqlite(db_path)
        elif engine == "duckdb":
            _test_duckdb(db_path)
        else:
            return False, f"Unsupported local database engine: {engine}", db_path
    except Exception as exc:
        return False, f"Could not open {engine} database read-only: {exc}", db_path

    return True, "Connection succeeded", db_path


SQLITE_HEADER = b"SQLite format 3\x00"
DUCKDB_MAGIC = b"DUCK"  # bytes 8-11 of a DuckDB database file


def detect_local_file_engine(db_path: Path) -> ConnectionEngine | None:
    """Return the engine a database file was written by, from its header, or None."""
    try:
        with open(db_path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return None
    if head.startswith(SQLITE_HEADER):
        return "sqlite"
    if head[8:12] == DUCKDB_MAGIC:
        return "duckdb"
    return None


def _test_sqlite(db_path: Path) -> None:
    deadline = time.monotonic() + 10
    with closing(connect_sqlite_readonly(db_path)) as conn:
        def progress_handler() -> int:
            return 1 if time.monotonic() >= deadline else 0

        conn.set_progress_handler(progress_handler, 10000)
        try:
            conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
        finally:
            conn.set_progress_handler(None, 0)


def _test_duckdb(db_path: Path) -> None:
    with connect_duckdb_readonly(db_path) as conn:
        conn.execute("SELECT 1").fetchone()


def validate_postgres_connection(
    *,
    host: str,
    port: int,
    database: str,
    username: str,
    password: str,
    sslmode: str = "prefer",
) -> tuple[bool, str]:
    if sslmode.strip() == "verify-ca" and not _user_root_certificate_exists():
        return False, (
            "verify-ca needs the database server's own CA certificate, which can't be added yet. "
            "Use verify-full to check the certificate against trusted CAs, "
            "or require to encrypt without checking it."
        )
    dsn = build_postgres_dsn(
        host=host,
        port=port,
        database=database,
        username=username,
        password=password,
        sslmode=sslmode,
    )
    try:
        _test_postgres(dsn)
    except Exception as exc:
        return False, f"Could not connect to postgres database read-only: {exc}"
    return True, "Connection succeeded"


def validate_mysql_connection(
    *,
    host: str,
    port: int,
    database: str,
    username: str,
    password: str,
) -> tuple[bool, str]:
    try:
        _test_mysql(
            host=host,
            port=port,
            database=database,
            username=username,
            password=password,
        )
    except Exception as exc:
        return False, f"Could not connect to mysql database: {exc}"
    return True, "Connection succeeded"


def build_postgres_dsn(
    *,
    host: str,
    port: int,
    database: str,
    username: str,
    password: str,
    sslmode: str = "prefer",
) -> str:
    host = host.strip()
    database = database.strip()
    username = username.strip()
    sslmode = sslmode.strip() or "prefer"
    if not host:
        raise ValueError("host is required")
    if not database:
        raise ValueError("database is required")
    if not username:
        raise ValueError("username is required")
    if port <= 0 or port > 65535:
        raise ValueError("port must be between 1 and 65535")
    if sslmode not in POSTGRES_SSLMODES:
        raise ValueError("invalid sslmode")
    user = quote(username, safe="")
    pwd = quote(password, safe="")
    db = quote(database, safe="")
    # Enforce read-only and query timeout at the connection/session level for
    # agent tools that connect directly through POSTGRES_DSN.
    options = quote(POSTGRES_READ_ONLY_OPTIONS, safe="")
    dsn = f"postgresql://{user}:{pwd}@{host}:{port}/{db}?sslmode={sslmode}&options={options}"
    # Certificate verification needs a root certificate. libpq otherwise looks for
    # ~/.postgresql/root.crt on the backend host, which users cannot provide, so verify
    # against the system trust store. "system" needs libpq 16+; older libpq would read
    # it as a file name, so keep the previous behaviour there.
    # verify-ca is left alone: libpq refuses it with sslrootcert=system.
    if sslmode == "verify-full" and _libpq_version() >= 160000:
        dsn += "&sslrootcert=system"
    return dsn


def postgres_read_only_dsn(dsn: str) -> str:
    """The DSN (URL or key=value form) with POSTGRES_READ_ONLY_OPTIONS added to its options,
    unless it already makes sessions read-only."""
    try:
        from psycopg.conninfo import conninfo_to_dict, make_conninfo
    except ModuleNotFoundError:
        from psycopg2.extensions import make_dsn, parse_dsn

        conninfo_to_dict, make_conninfo = parse_dsn, (lambda **kw: make_dsn(**kw))
    params = {k: v for k, v in conninfo_to_dict(dsn).items() if v is not None}
    options = str(params.get("options") or "")
    if "default_transaction_read_only=on" in options:
        return dsn
    params["options"] = f"{options} {POSTGRES_READ_ONLY_OPTIONS}".strip()
    return make_conninfo(**params)


def _user_root_certificate_exists() -> bool:
    """libpq's default CA file for verify-ca, on the backend host."""
    return (Path.home() / ".postgresql" / "root.crt").is_file()


def _libpq_version() -> int:
    """libpq version as an integer (160000 = 16.0), or 0 when no driver is installed."""
    try:
        import psycopg

        return psycopg.pq.version()
    except ModuleNotFoundError:
        pass
    try:
        import psycopg2.extensions

        return psycopg2.extensions.libpq_version()
    except ModuleNotFoundError:
        return 0


def build_mysql_dsn(
    *,
    host: str,
    port: int,
    database: str,
    username: str,
    password: str,
) -> str:
    host = host.strip()
    database = database.strip()
    username = username.strip()
    if not host:
        raise ValueError("host is required")
    if not database:
        raise ValueError("database is required")
    if not username:
        raise ValueError("username is required")
    if port <= 0 or port > 65535:
        raise ValueError("port must be between 1 and 65535")
    user = quote_plus(username)
    pwd = quote_plus(password)
    db = quote(database, safe="")
    return f"mysql://{user}:{pwd}@{host}:{port}/{db}"


def mask_postgres_location(host: str, port: int, database: str, username: str) -> str:
    return f"{username.strip()}@{host.strip()}:{port}/{database.strip()}"


def mask_mysql_location(host: str, port: int, database: str, username: str) -> str:
    return f"{username.strip()}@{host.strip()}:{port}/{database.strip()}"


def _test_postgres(dsn: str) -> None:
    try:
        import psycopg

        with psycopg.connect(dsn, connect_timeout=10) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        return
    except ModuleNotFoundError:
        pass

    import psycopg2

    conn = psycopg2.connect(dsn, connect_timeout=10)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    finally:
        conn.close()


def _test_mysql(
    *,
    host: str,
    port: int,
    database: str,
    username: str,
    password: str,
) -> None:
    host = host.strip()
    database = database.strip()
    username = username.strip()
    if not host:
        raise ValueError("host is required")
    if not database:
        raise ValueError("database is required")
    if not username:
        raise ValueError("username is required")
    if port <= 0 or port > 65535:
        raise ValueError("port must be between 1 and 65535")

    import pymysql

    conn = pymysql.connect(
        host=host,
        port=port,
        user=username,
        password=password,
        database=database,
        connect_timeout=10,
        read_timeout=10,
        write_timeout=10,
        charset="utf8mb4",
        autocommit=True,
        cursorclass=pymysql.cursors.Cursor,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            cur.execute("SELECT 1")
            cur.fetchone()
    finally:
        conn.close()
