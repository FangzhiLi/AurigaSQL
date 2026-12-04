"""Engines, disposable database instances and raw (outside-AurigaSQL) access for the stress tests."""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import shutil
import sqlite3
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

REPO = Path(__file__).resolve().parents[2]
for p in (REPO / "backend", REPO / "src"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from data.models import DataSource  # noqa: E402
from data.writes.adapters import DuckDbWriteAdapter, PostgresWriteAdapter, SqliteWriteAdapter  # noqa: E402
from data.writes.log import WriteLog  # noqa: E402
from data.writes.service import WriteService  # noqa: E402

ENGINES = ("sqlite", "duckdb", "postgres")
_counter = itertools.count()


def qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def sqlite_affinity(declared: str | None) -> str:
    """SQLite's column affinity rules (https://www.sqlite.org/datatype3.html#determination_of_column_affinity)."""
    d = (declared or "").upper()
    if "INT" in d:
        return "integer"
    if any(s in d for s in ("CHAR", "CLOB", "TEXT")):
        return "text"
    if not d or "BLOB" in d:
        return "blob"
    if any(s in d for s in ("REAL", "FLOA", "DOUB")):
        return "real"
    return "numeric"


@dataclass
class Table:
    name: str
    pk: list[str]
    rows: int
    columns: list[dict]  # name, declared, kind

    @property
    def non_pk(self) -> list[dict]:
        return [c for c in self.columns if c["name"] not in self.pk]

    def col(self, name: str) -> dict:
        return next(c for c in self.columns if c["name"] == name)


class Fixtures:
    def __init__(self, root: Path, pg_admin_dsn: str | None):
        self.root = Path(root)
        self.pg_admin_dsn = pg_admin_dsn
        data = json.loads((self.root / "fixtures.json").read_text(encoding="utf-8"))
        self.dbs: dict[str, dict[str, Table]] = {
            db: {t: Table(t, m["pk"], m["rows"], m["columns"]) for t, m in d["tables"].items()}
            for db, d in data["dbs"].items()
        }

    def engines(self) -> list[str]:
        return [e for e in ENGINES if e != "postgres" or self.pg_admin_dsn]


def norm(v: Any) -> Any:
    """A comparable, hashable form of a raw value read from any engine."""
    if isinstance(v, float):
        return ("f", v if v != int(v) or abs(v) > 2**53 else int(v)) if v == v else ("nan",)
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, Decimal):
        return ("f", float(v)) if v != int(v) else ("f", int(v))
    if isinstance(v, int):
        return ("f", v)
    if isinstance(v, (date, datetime)):
        return ("d", v.isoformat())
    if isinstance(v, uuid.UUID):
        return str(v)
    return v


def norm_row(row: dict | None) -> tuple | None:
    if row is None:
        return None
    return tuple(sorted((k, norm(v)) for k, v in row.items()))


class Instance:
    """A writable copy of one BIRD database on one engine, with its own write log."""

    def __init__(self, fx: Fixtures, engine: str, db: str, workdir: Path, *, existing: dict | None = None):
        self.fx, self.engine, self.db = fx, engine, db
        self.tables = fx.dbs[db]
        self.n = next(_counter)
        self.workdir = Path(workdir) / f"{engine}-{db}-{os.getpid()}-{self.n}"
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.ph = "%s" if engine == "postgres" else "?"
        if existing:  # a child process attaching to the parent's instance
            self.path, self.dsn, self.dbname = existing.get("path"), existing.get("dsn"), existing.get("dbname")
        elif engine in ("sqlite", "duckdb"):
            ext = "sqlite" if engine == "sqlite" else "duckdb"
            self.path = str(self.workdir / f"{db}.{ext}")
            shutil.copy2(fx.root / engine / f"{db}.{ext}", self.path)
            self.dsn = self.dbname = None
        else:
            import psycopg
            from psycopg.conninfo import make_conninfo

            self.path = None
            self.dbname = f"stress_run_{os.getpid()}_{self.n}"
            with psycopg.connect(fx.pg_admin_dsn, autocommit=True) as admin:
                admin.execute(f"CREATE DATABASE {qi(self.dbname)} TEMPLATE {qi(f'stress_{db}_orig')}")
            self.dsn = make_conninfo(fx.pg_admin_dsn, dbname=self.dbname)
        self._pg = None
        self.source = DataSource(
            id=f"stress:{engine}:{db}:{os.getpid()}:{self.n}", source_group="stress", engine=engine,
            display_name=f"{db} ({engine})", ready=True, db_path=self.path, dsn=self.dsn,
        )
        self.log_path = self.workdir / "write_log.json"

    def handle(self) -> dict:
        return {"path": self.path, "dsn": self.dsn, "dbname": self.dbname}

    def adapter(self):
        if self.engine == "sqlite":
            return SqliteWriteAdapter(self.path)
        if self.engine == "duckdb":
            return DuckDbWriteAdapter(self.path)
        return PostgresWriteAdapter(self.dsn)

    def service(self, log: WriteLog | None = None) -> WriteService:
        return WriteService(self.source, self.adapter(), log or WriteLog(self.log_path))

    # ---- raw access, outside AurigaSQL ----

    def _connect(self):
        if self.engine == "sqlite":
            return sqlite3.connect(self.path, timeout=60, isolation_level=None)
        if self.engine == "duckdb":
            import duckdb

            return duckdb.connect(self.path)
        import psycopg

        if self._pg is None or self._pg.closed:
            self._pg = psycopg.connect(self.dsn, autocommit=True)
        return self._pg

    def _release(self, conn) -> None:
        if self.engine != "postgres":
            conn.close()

    def query(self, sql: str, params: list | tuple = ()) -> tuple[list[str], list[tuple]]:
        conn = self._connect()
        try:
            cur = conn.execute(sql, list(params)) if params else conn.execute(sql)  # no params: psycopg leaves % alone
            names = [d[0] for d in cur.description] if cur.description else []
            return names, cur.fetchall() if cur.description else []
        finally:
            self._release(conn)

    def execute(self, sql: str, params: list | tuple = ()) -> None:
        conn = self._connect()
        try:
            conn.execute(sql, list(params)) if params else conn.execute(sql)
        finally:
            self._release(conn)

    def key_filter(self, pk: list[str], keys: list[tuple]) -> tuple[str, list]:
        one = "(" + " AND ".join(f"{qi(c)} = {self.ph}" for c in pk) + ")"
        return " OR ".join([one] * len(keys)), [v for k in keys for v in k]

    def rows_by_keys(self, table: str, keys: list[tuple]) -> dict[tuple, dict]:
        pk = self.tables[table].pk
        out: dict[tuple, dict] = {}
        keys = list(dict.fromkeys(keys))
        for i in range(0, len(keys), 200):
            chunk = keys[i : i + 200]
            where, params = self.key_filter(pk, chunk)
            names, rows = self.query(f"SELECT * FROM {qi(table)} WHERE {where}", params)
            for r in rows:
                row = dict(zip(names, r))
                out[tuple(row[c] for c in pk)] = row
        return out

    def sample_keys(self, table: str, n: int, rng) -> list[tuple]:
        """n distinct keys spread over the table (every k-th row in key order, from a random offset)."""
        t = self.tables[table]
        cols = ", ".join(qi(c) for c in t.pk)
        step = max(1, t.rows // max(1, n))
        offset = rng.randrange(step)
        # % is a placeholder for psycopg, and / is float division in DuckDB
        mod = f"mod(rn, {step})" if self.engine == "postgres" else f"rn % {step}"
        sql = (f"SELECT {cols} FROM (SELECT {cols}, row_number() OVER (ORDER BY {cols}) - 1 AS rn FROM {qi(table)}) s "
               f"WHERE {mod} = {offset} LIMIT {n}")
        return [tuple(r) for r in self.query(sql)[1]]

    def max_value(self, table: str, column: str) -> Any:
        return self.query(f"SELECT max({qi(column)}) FROM {qi(table)}")[1][0][0]

    def table_hashes(self, table: str, exclude: set[tuple] = frozenset()) -> tuple[str, str]:
        """(hash of every row, hash of the rows whose key is not in exclude), both in key order."""
        t = self.tables[table]
        order = ", ".join(qi(c) for c in t.pk) if t.pk else "1"
        full, rest = hashlib.sha256(), hashlib.sha256()
        conn = self._connect()
        try:
            cur = conn.execute(f"SELECT * FROM {qi(table)} ORDER BY {order}")
            names = [d[0] for d in cur.description]
            idx = [names.index(c) for c in t.pk]
            while True:
                batch = cur.fetchmany(5000)
                if not batch:
                    break
                for r in batch:
                    line = repr(tuple(norm(v) for v in r)).encode()
                    full.update(line)
                    if tuple(r[i] for i in idx) not in exclude:
                        rest.update(line)
        finally:
            self._release(conn)
        return full.hexdigest(), rest.hexdigest()

    def drop(self) -> None:
        if self._pg is not None:
            self._pg.close()
        if self.engine == "postgres" and self.dbname:
            import psycopg

            with psycopg.connect(self.fx.pg_admin_dsn, autocommit=True) as admin:
                admin.execute(f"DROP DATABASE IF EXISTS {qi(self.dbname)} WITH (FORCE)")
        shutil.rmtree(self.workdir, ignore_errors=True)


def literal(engine: str, v: Any) -> str:
    """v as an SQL literal for this engine."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v)
    if isinstance(v, date):
        return f"'{v.isoformat()}'" if engine == "sqlite" else f"DATE '{v.isoformat()}'"
    return "'" + str(v).replace("'", "''") + "'"


@dataclass
class Tally:
    """Counts of outcomes by name, plus the first few examples of anything unexpected."""
    counts: dict[str, int] = field(default_factory=dict)
    problems: list[dict] = field(default_factory=list)

    def add(self, name: str, n: int = 1) -> None:
        self.counts[name] = self.counts.get(name, 0) + n

    def problem(self, kind: str, **detail) -> None:
        self.add(f"PROBLEM:{kind}")
        if sum(1 for p in self.problems if p["kind"] == kind) < 5:
            self.problems.append({"kind": kind, **{k: str(v)[:600] for k, v in detail.items()}})

    def merge(self, other: "Tally") -> None:
        for k, v in other.counts.items():
            self.add(k, v)
        self.problems.extend(other.problems)
