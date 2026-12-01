"""Engine adapters: capture row changes with temporary triggers and run locked row operations."""

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, ContextManager, Iterator, Literal, Protocol

from data.models import DataSource
from data.writes.guard import WriteRejected, WriteStatement

_CHUNK = 200


@dataclass
class RowChange:
    op: Literal["insert", "update", "delete"]
    before: dict | None
    after: dict | None


# ---- JSON-safe value codec -------------------------------------------------

def encode_value(v: Any) -> Any:
    if isinstance(v, (bytes, bytearray, memoryview)):
        raise WriteRejected("Binary column values are not supported for previewable writes.")
    if isinstance(v, Decimal):
        return {"$decimal": str(v)}
    if isinstance(v, datetime):
        return {"$ts": v.isoformat()}
    if isinstance(v, date):
        return {"$ts": v.isoformat()}
    if isinstance(v, dict):
        return {k: encode_value(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [encode_value(x) for x in v]
    return v


def decode_value(v: Any) -> Any:
    if isinstance(v, dict):
        if set(v) == {"$decimal"}:
            return Decimal(v["$decimal"])
        if set(v) == {"$ts"}:
            text = v["$ts"]
            return date.fromisoformat(text) if len(text) == 10 else datetime.fromisoformat(text)
        return {k: decode_value(x) for k, x in v.items()}
    if isinstance(v, list):
        return [decode_value(x) for x in v]
    return v


def _encode_row(row: dict) -> dict:
    return {k: encode_value(v) for k, v in row.items()}


def _decode_row(row: dict) -> dict:
    return {k: decode_value(v) for k, v in row.items()}


def _qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _strip_sql(sql: str) -> str:
    text = sql.strip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    return text


def _chunks(items: list, size: int = _CHUNK) -> Iterator[list]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _key_filter(pk: list[str], keys: list[tuple], ph: str) -> tuple[str, list]:
    one = "(" + " AND ".join(f"{_qi(c)} = {ph}" for c in pk) + ")"
    params: list = []
    for key in keys:
        params.extend(key)
    return " OR ".join([one] * len(keys)), params


class RowTxn(Protocol):
    def fetch(self, table: str, pk: list[str], keys: list[tuple]) -> dict[tuple, dict | None]: ...
    def delete(self, table: str, pk: list[str], keys: list[tuple]) -> None: ...
    def insert(self, table: str, rows: list[dict]) -> None: ...
    def update(self, table: str, pk: list[str], rows: list[dict]) -> None: ...


class WriteAdapter(Protocol):
    def primary_key(self, table: str) -> list[str]: ...

    def run_captured(
        self,
        stmt: WriteStatement,
        *,
        commit: bool,
        verify: Callable[[list[RowChange]], None] | None = None,
    ) -> list[RowChange]: ...

    def transaction(self) -> ContextManager[RowTxn]: ...


def _changes_from(rows: list[tuple[str, Any, Any]], normalise: Callable[[dict | None], dict | None]) -> list[RowChange]:
    return [RowChange(op, normalise(before), normalise(after)) for op, before, after in rows]


# ---- SQLite ----------------------------------------------------------------

class _SqliteTxn:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    @staticmethod
    def _param(v: Any) -> Any:
        v = decode_value(v)
        if isinstance(v, Decimal):
            return str(v)
        if isinstance(v, datetime):
            return v.isoformat(sep=" ")
        if isinstance(v, date):
            return v.isoformat()
        if isinstance(v, (dict, list)):
            return json.dumps(encode_value(v))
        return v

    def fetch(self, table, pk, keys):
        found: dict[tuple, dict] = {}
        keys = [tuple(decode_value(x) for x in k) for k in keys]
        for chunk in _chunks(keys):
            where, params = _key_filter(pk, chunk, "?")
            cur = self.conn.execute(
                f"SELECT * FROM {_qi(table)} WHERE {where}", [self._param(p) for p in params]
            )
            names = [d[0] for d in cur.description]
            for values in cur.fetchall():
                row = dict(zip(names, values))
                found[tuple(row[c] for c in pk)] = _encode_row(row)
        return {k: found.get(tuple(decode_value(x) for x in k)) for k in keys}

    def delete(self, table, pk, keys):
        for chunk in _chunks(list(keys)):
            where, params = _key_filter(pk, chunk, "?")
            self.conn.execute(f"DELETE FROM {_qi(table)} WHERE {where}", [self._param(p) for p in params])

    def insert(self, table, rows):
        for row in rows:
            cols = list(row)
            self.conn.execute(
                f"INSERT INTO {_qi(table)} ({', '.join(_qi(c) for c in cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                [self._param(row[c]) for c in cols],
            )

    def update(self, table, pk, rows):
        for row in rows:
            sets = [c for c in row if c not in pk]
            if not sets:
                continue
            self.conn.execute(
                f"UPDATE {_qi(table)} SET {', '.join(f'{_qi(c)} = ?' for c in sets)} "
                f"WHERE {' AND '.join(f'{_qi(c)} = ?' for c in pk)}",
                [self._param(row[c]) for c in sets] + [self._param(row[c]) for c in pk],
            )


class SqliteWriteAdapter:
    def __init__(self, db_path: str):
        self.db_path = str(db_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=30)
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def primary_key(self, table: str) -> list[str]:
        conn = self._connect()
        try:
            info = conn.execute(f"PRAGMA table_info({_qi(table)})").fetchall()
        finally:
            conn.close()
        return [r[1] for r in sorted((r for r in info if r[5] > 0), key=lambda r: r[5])]

    def run_captured(self, stmt, *, commit, verify=None):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                changes = self._capture(conn, stmt)
                if verify is not None:
                    verify(changes)
                conn.execute("COMMIT" if commit else "ROLLBACK")
                return changes
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def _capture(self, conn: sqlite3.Connection, stmt: WriteStatement) -> list[RowChange]:
        table = stmt.table
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({_qi(table)})").fetchall()]
        if not cols:
            raise WriteRejected(f"Table {table} does not exist.")
        conn.execute("CREATE TEMP TABLE _aw_changes (seq INTEGER PRIMARY KEY AUTOINCREMENT, op TEXT, before TEXT, after TEXT)")

        def obj(ref: str) -> str:
            return "json_object(" + ", ".join(f"'{c.replace(chr(39), chr(39) * 2)}', {ref}.{_qi(c)}" for c in cols) + ")"

        specs = [
            ("insert", "INSERT", "NULL", obj("NEW")),
            ("update", "UPDATE", obj("OLD"), obj("NEW")),
            ("delete", "DELETE", obj("OLD"), "NULL"),
        ]
        for op, event, before, after in specs:
            conn.execute(
                f"CREATE TEMP TRIGGER _aw_{op} AFTER {event} ON {_qi(table)} FOR EACH ROW BEGIN "
                f"INSERT INTO _aw_changes (op, before, after) VALUES ('{op}', {before}, {after}); END"
            )
        try:
            conn.execute(_strip_sql(stmt.sql))
        except sqlite3.Error as exc:
            if "BLOB" in str(exc).upper() and "JSON" in str(exc).upper():
                raise WriteRejected("Binary column values are not supported for previewable writes.") from exc
            raise
        raw = conn.execute("SELECT op, before, after FROM _aw_changes ORDER BY seq").fetchall()
        for op, *_ in specs:
            conn.execute(f"DROP TRIGGER _aw_{op}")
        conn.execute("DROP TABLE _aw_changes")

        def norm(text: str | None) -> dict | None:
            return None if text is None else _encode_row(json.loads(text))

        return _changes_from(raw, norm)

    @contextmanager
    def transaction(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield _SqliteTxn(conn)
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
        finally:
            conn.close()


# ---- Postgres --------------------------------------------------------------

_PG_COLUMNS_SQL = """
SELECT a.attname, coalesce(bt.typname, t.typname)
FROM pg_attribute a
JOIN pg_type t ON t.oid = a.atttypid
LEFT JOIN pg_type bt ON bt.oid = t.typbasetype AND t.typtype = 'd'
WHERE a.attrelid = to_regclass(%s) AND a.attnum > 0 AND NOT a.attisdropped
"""


def _pg_column_types(conn, table: str) -> dict[str, str]:
    rows = conn.execute(_PG_COLUMNS_SQL, (_qi(table),)).fetchall()
    if not rows:
        raise WriteRejected(f"Table {table} does not exist.")
    return dict(rows)


def _pg_normaliser(types: dict[str, str]) -> Callable[[Any], dict | None]:
    """Turn a to_jsonb text image into a JSON-safe row using the catalog column types."""

    def norm(text: str | None) -> dict | None:
        if text is None:
            return None
        raw = json.loads(text, parse_float=Decimal, parse_int=int)
        out = {}
        for name, value in raw.items():
            typ = types.get(name)
            if value is None:
                out[name] = None
            elif typ == "bytea":
                raise WriteRejected("Binary column values are not supported for previewable writes.")
            elif typ == "numeric":
                out[name] = {"$decimal": str(Decimal(value) if not isinstance(value, Decimal) else value)}
            elif typ in ("float4", "float8"):
                out[name] = float(value) if not isinstance(value, str) else value
            elif typ in ("timestamp", "timestamptz", "date"):
                out[name] = {"$ts": value}
            else:
                out[name] = _plain(value)
        return out

    return norm


def _plain(value: Any) -> Any:
    """Collapse parse_float=Decimal results (json/jsonb columns) back to plain numbers."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _plain(x) for k, x in value.items()}
    if isinstance(value, list):
        return [_plain(x) for x in value]
    return value


class _PgTxn:
    def __init__(self, conn):
        self.conn = conn

    @staticmethod
    def _param(v: Any) -> Any:
        from psycopg.types.json import Jsonb

        v = decode_value(v)
        if isinstance(v, (dict, list)):
            return Jsonb(encode_value(v))
        return v

    def fetch(self, table, pk, keys):
        norm = _pg_normaliser(_pg_column_types(self.conn, table))
        found: dict[tuple, dict] = {}
        keys = [tuple(decode_value(x) for x in k) for k in keys]
        for chunk in _chunks(keys):
            where, params = _key_filter(pk, chunk, "%s")
            rows = self.conn.execute(
                f"SELECT to_jsonb(t)::text FROM {_qi(table)} t WHERE {where} FOR UPDATE",
                [self._param(p) for p in params],
            ).fetchall()
            for (text,) in rows:
                row = norm(text)
                found[tuple(decode_value(row[c]) for c in pk)] = row
        return {k: found.get(k) for k in keys}

    def delete(self, table, pk, keys):
        for chunk in _chunks(list(keys)):
            where, params = _key_filter(pk, chunk, "%s")
            self.conn.execute(f"DELETE FROM {_qi(table)} WHERE {where}", [self._param(p) for p in params])

    def insert(self, table, rows):
        for row in rows:
            cols = list(row)
            self.conn.execute(
                f"INSERT INTO {_qi(table)} ({', '.join(_qi(c) for c in cols)}) OVERRIDING SYSTEM VALUE "
                f"VALUES ({', '.join('%s' for _ in cols)})",
                [self._param(row[c]) for c in cols],
            )

    def update(self, table, pk, rows):
        for row in rows:
            sets = [c for c in row if c not in pk]
            if not sets:
                continue
            self.conn.execute(
                f"UPDATE {_qi(table)} SET {', '.join(f'{_qi(c)} = %s' for c in sets)} "
                f"WHERE {' AND '.join(f'{_qi(c)} = %s' for c in pk)}",
                [self._param(row[c]) for c in sets] + [self._param(row[c]) for c in pk],
            )


class PostgresWriteAdapter:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def _connect(self):
        import psycopg

        return psycopg.connect(self.dsn)

    def primary_key(self, table: str) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT a.attname
                FROM pg_index i
                CROSS JOIN LATERAL unnest(i.indkey) WITH ORDINALITY AS k(attnum, ord)
                JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
                WHERE i.indrelid = to_regclass(%s) AND i.indisprimary
                ORDER BY k.ord
                """,
                (_qi(table),),
            ).fetchall()
        return [r[0] for r in rows]

    def run_captured(self, stmt, *, commit, verify=None):
        conn = self._connect()
        try:
            try:
                changes = self._capture(conn, stmt)
                if verify is not None:
                    verify(changes)
            except BaseException:
                conn.rollback()
                raise
            conn.commit() if commit else conn.rollback()
            return changes
        finally:
            conn.close()

    def _capture(self, conn, stmt: WriteStatement) -> list[RowChange]:
        table = stmt.table
        norm = _pg_normaliser(_pg_column_types(conn, table))
        conn.execute(
            "CREATE TEMP TABLE _aw_changes (seq bigserial PRIMARY KEY, op text, before jsonb, after jsonb) "
            "ON COMMIT DROP"
        )
        conn.execute(
            "CREATE FUNCTION pg_temp._aw_capture() RETURNS trigger LANGUAGE plpgsql AS $f$ BEGIN "
            "IF TG_OP = 'INSERT' THEN INSERT INTO pg_temp._aw_changes (op, after) VALUES ('insert', to_jsonb(NEW)); "
            "ELSIF TG_OP = 'UPDATE' THEN INSERT INTO pg_temp._aw_changes (op, before, after) "
            "VALUES ('update', to_jsonb(OLD), to_jsonb(NEW)); "
            "ELSE INSERT INTO pg_temp._aw_changes (op, before) VALUES ('delete', to_jsonb(OLD)); END IF; "
            "RETURN NULL; END $f$"
        )
        conn.execute(
            f"CREATE TRIGGER _aw_capture AFTER INSERT OR UPDATE OR DELETE ON {_qi(table)} "
            "FOR EACH ROW EXECUTE FUNCTION pg_temp._aw_capture()"
        )
        conn.execute(_strip_sql(stmt.sql))
        raw = conn.execute("SELECT op, before::text, after::text FROM pg_temp._aw_changes ORDER BY seq").fetchall()
        conn.execute(f"DROP TRIGGER _aw_capture ON {_qi(table)}")
        conn.execute("DROP FUNCTION pg_temp._aw_capture()")
        return _changes_from(raw, norm)

    @contextmanager
    def transaction(self):
        conn = self._connect()
        try:
            try:
                yield _PgTxn(conn)
            except BaseException:
                conn.rollback()
                raise
            else:
                conn.commit()
        finally:
            conn.close()


def adapter_for(source: DataSource) -> WriteAdapter:
    if source.engine == "sqlite" and source.db_path:
        return SqliteWriteAdapter(str(source.db_path))
    if source.engine == "postgres" and source.dsn:
        return PostgresWriteAdapter(source.dsn)
    raise WriteRejected(f"Writes are not supported for {source.engine} sources.")
