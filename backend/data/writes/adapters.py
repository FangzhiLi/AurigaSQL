"""Engine adapters: capture row changes with temporary triggers and run locked row operations."""

import json
import sqlite3
import time
from pathlib import Path
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, ContextManager, Iterator, Literal, Protocol

from data import demo_copies
from data.models import DataSource
from data.writes.guard import WriteRejected, WriteStatement

_CHUNK = 200
_SQLITE_MAX_VARS = 900
_FK_SIDE_EFFECTS = {"CASCADE", "SET NULL", "SET DEFAULT"}
# Like the agent's read paths: a write (or revert) transaction may not run longer than this.
WRITE_TIMEOUT_SECS = 60
# Bound how long Postgres capture waits for ACCESS EXCLUSIVE so a long external query cannot stall table readers.
PG_LOCK_TIMEOUT_SECS = 5


@dataclass
class RowChange:
    op: Literal["insert", "update", "delete"]
    before: dict | None
    after: dict | None


# ---- JSON-safe value codec -------------------------------------------------

def encode_value(v: Any) -> Any:
    if isinstance(v, (bytes, bytearray, memoryview)):
        raise WriteRejected("Binary column values are not supported for previewable writes.", "unsafe_table")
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
    if not pk:
        raise WriteRejected("The table has no primary key, so its rows cannot be addressed.", "unsafe_table")
    one = "(" + " AND ".join(f"{_qi(c)} = {ph}" for c in pk) + ")"
    params: list = []
    for key in keys:
        params.extend(key)
    return " OR ".join([one] * len(keys)), params


class RowTxn(Protocol):
    def fetch(self, table: str, pk: list[str], keys: list[tuple]) -> dict[tuple, dict | None]:
        """Lock and read rows. Keys may hold encoded or decoded values; the result is keyed by the
        caller's original key tuples and rows come back in the same encoded form as RowChange."""

    # Each returns the number of rows it affected (update: rows matched).
    def delete(self, table: str, pk: list[str], keys: list[tuple]) -> int: ...
    def insert(self, table: str, rows: list[dict]) -> int: ...
    def update(self, table: str, pk: list[str], rows: list[dict]) -> int: ...


class WriteAdapter(Protocol):
    def primary_key(self, table: str) -> list[str]: ...

    def check_table(self, table: str) -> None:
        """Raise WriteRejected when a write to the table could have effects capture cannot see."""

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
        return v

    def fetch(self, table, pk, keys):
        found: dict[tuple, dict] = {}
        keys = list(keys)
        bound = [tuple(self._param(x) for x in k) for k in keys]
        for chunk in _chunks(bound, max(1, _SQLITE_MAX_VARS // max(1, len(pk)))):
            where, params = _key_filter(pk, chunk, "?")
            cur = self.conn.execute(f"SELECT * FROM {_qi(table)} WHERE {where}", params)
            names = [d[0] for d in cur.description]
            for values in cur.fetchall():
                row = dict(zip(names, values))
                found[tuple(row[c] for c in pk)] = _encode_row(row)
        return {k: found.get(b) for k, b in zip(keys, bound)}

    def delete(self, table, pk, keys):
        count = 0
        bound = [tuple(self._param(x) for x in k) for k in keys]
        for chunk in _chunks(bound, max(1, _SQLITE_MAX_VARS // max(1, len(pk)))):
            where, params = _key_filter(pk, chunk, "?")
            count += self.conn.execute(f"DELETE FROM {_qi(table)} WHERE {where}", params).rowcount
        return count

    def insert(self, table, rows):
        count = 0
        for row in rows:
            cols = list(row)
            count += self.conn.execute(
                f"INSERT INTO {_qi(table)} ({', '.join(_qi(c) for c in cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                [self._param(row[c]) for c in cols],
            ).rowcount
        return count

    def update(self, table, pk, rows):
        count = 0
        for row in rows:
            sets = [c for c in row if c not in pk]
            if not sets:
                continue  # nothing to set; not counted
            count += self.conn.execute(
                f"UPDATE {_qi(table)} SET {', '.join(f'{_qi(c)} = ?' for c in sets)} "
                f"WHERE {' AND '.join(f'{_qi(c)} = ?' for c in pk)}",
                [self._param(row[c]) for c in sets] + [self._param(row[c]) for c in pk],
            ).rowcount
        return count


class SqliteWriteAdapter:
    def __init__(self, db_path: str, must_exist: bool = False):
        self.db_path = str(db_path)
        self.must_exist = must_exist

    def _connect(self) -> sqlite3.Connection:
        if self.must_exist:
            # mode=rw: a copy deleted under an open chat raises instead of becoming an empty DB.
            conn = sqlite3.connect(
                f"{Path(self.db_path).resolve().as_uri()}?mode=rw", uri=True, isolation_level=None, timeout=30
            )
        else:
            conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=30)
        conn.execute("PRAGMA busy_timeout = 30000")
        # Interrupt the connection's statements once WRITE_TIMEOUT_SECS have passed.
        deadline = time.monotonic() + WRITE_TIMEOUT_SECS
        conn.set_progress_handler(lambda: 1 if time.monotonic() >= deadline else 0, 10000)
        return conn

    @staticmethod
    def _rollback(conn: sqlite3.Connection) -> None:
        with suppress(Exception):
            if conn.in_transaction:
                conn.execute("ROLLBACK")

    def check_table(self, table: str) -> None:
        conn = self._connect()
        try:
            xinfo = conn.execute(f"PRAGMA table_xinfo({_qi(table)})").fetchall()
            if not xinfo:
                raise WriteRejected(f"Table {table} does not exist.", "unsafe_table")
            if any(r[6] in (2, 3) for r in xinfo):
                raise WriteRejected(f"Table {table} has generated columns, which cannot be previewed or reverted.", "unsafe_table")
            if conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='trigger' AND tbl_name = ? COLLATE NOCASE", (table,)
            ).fetchone()[0]:
                raise WriteRejected(f"Table {table} has triggers, which can change other rows.", "unsafe_table")
            for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                for fk in conn.execute(f"PRAGMA foreign_key_list({_qi(name)})").fetchall():
                    actions = {str(fk[5]).upper(), str(fk[6]).upper()}
                    if str(fk[2]).lower() == table.lower() and actions & _FK_SIDE_EFFECTS:
                        raise WriteRejected(
                            f"Table {name} references {table} with a cascading foreign key, "
                            "so a write could change other tables.",
                            "unsafe_table",
                        )
        finally:
            conn.close()

    def primary_key(self, table: str) -> list[str]:
        conn = self._connect()
        try:
            info = conn.execute(f"PRAGMA table_info({_qi(table)})").fetchall()
        finally:
            conn.close()
        return [r[1] for r in sorted((r for r in info if r[5] > 0), key=lambda r: r[5])]

    def run_captured(self, stmt, *, commit, verify=None):
        self.check_table(stmt.table)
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
                self._rollback(conn)
                raise
        finally:
            conn.close()

    def _capture(self, conn: sqlite3.Connection, stmt: WriteStatement) -> list[RowChange]:
        table = stmt.table
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({_qi(table)})").fetchall()]
        if not cols:
            raise WriteRejected(f"Table {table} does not exist.", "unsafe_table")
        n = len(cols)
        # Untyped temp columns keep raw storage values, so REAL keeps full precision (no JSON text).
        slots = [f"b{i}" for i in range(n)] + [f"a{i}" for i in range(n)]
        conn.execute(f"CREATE TEMP TABLE _aw_changes (seq INTEGER PRIMARY KEY AUTOINCREMENT, op, {', '.join(slots)})")

        def refs(ref: str | None) -> list[str]:
            return [f"{ref}.{_qi(c)}" if ref else "NULL" for c in cols]

        specs = [
            ("insert", "INSERT", None, "NEW"),
            ("update", "UPDATE", "OLD", "NEW"),
            ("delete", "DELETE", "OLD", None),
        ]
        for op, event, old, new in specs:
            values = ", ".join([f"'{op}'"] + refs(old) + refs(new))
            conn.execute(
                f"CREATE TEMP TRIGGER _aw_{op} AFTER {event} ON {_qi(table)} FOR EACH ROW BEGIN "
                f"INSERT INTO _aw_changes (op, {', '.join(slots)}) VALUES ({values}); END"
            )
        conn.execute(_strip_sql(stmt.sql))
        raw = conn.execute("SELECT * FROM _aw_changes ORDER BY seq").fetchall()
        for op, *_ in specs:
            conn.execute(f"DROP TRIGGER _aw_{op}")
        conn.execute("DROP TABLE _aw_changes")

        changes = []
        for _seq, op, *vals in raw:
            before = None if op == "insert" else _encode_row(dict(zip(cols, vals[:n])))
            after = None if op == "delete" else _encode_row(dict(zip(cols, vals[n:])))
            changes.append(RowChange(op, before, after))
        return changes

    @contextmanager
    def transaction(self):
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield _SqliteTxn(conn)
            except BaseException:
                self._rollback(conn)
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
        raise WriteRejected(f"Table {table} does not exist.", "unsafe_table")
    return dict(rows)


_PG_SUPPORTED_TYPES = {
    "int2", "int4", "int8", "numeric", "float4", "float8", "text", "varchar", "bpchar",
    "bool", "date", "timestamp", "timestamptz", "uuid",
}


def _pg_require_supported_types(table: str, types: dict[str, str]) -> None:
    for name, typ in types.items():
        if typ not in _PG_SUPPORTED_TYPES:
            raise WriteRejected(f"Column {table}.{name} has type {typ.lstrip('_')}, which cannot be previewed or reverted.", "unsafe_table")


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
            elif typ == "numeric":
                out[name] = {"$decimal": str(Decimal(value) if not isinstance(value, Decimal) else value)}
            elif typ in ("float4", "float8"):
                out[name] = float(value) if not isinstance(value, str) else value
            elif typ in ("timestamp", "timestamptz", "date"):
                out[name] = {"$ts": value}
            else:
                out[name] = value
        return out

    return norm


class _PgTxn:
    def __init__(self, conn):
        self.conn = conn

    @staticmethod
    def _param(v: Any) -> Any:
        return decode_value(v)

    def fetch(self, table, pk, keys):
        norm = _pg_normaliser(_pg_column_types(self.conn, table))
        found: dict[tuple, dict] = {}
        keys = list(keys)
        decoded = [tuple(decode_value(x) for x in k) for k in keys]
        for chunk in _chunks(decoded):
            where, params = _key_filter(pk, chunk, "%s")
            rows = self.conn.execute(
                f"SELECT to_jsonb(t)::text FROM {_qi(table)} t WHERE {where} FOR UPDATE", params
            ).fetchall()
            for (text,) in rows:
                row = norm(text)
                found[tuple(decode_value(row[c]) for c in pk)] = row
        return {k: found.get(d) for k, d in zip(keys, decoded)}

    def delete(self, table, pk, keys):
        count = 0
        for chunk in _chunks(list(keys)):
            where, params = _key_filter(pk, chunk, "%s")
            count += self.conn.execute(
                f"DELETE FROM {_qi(table)} WHERE {where}", [self._param(p) for p in params]
            ).rowcount
        return count

    def insert(self, table, rows):
        count = 0
        for row in rows:
            cols = list(row)
            count += self.conn.execute(
                f"INSERT INTO {_qi(table)} ({', '.join(_qi(c) for c in cols)}) OVERRIDING SYSTEM VALUE "
                f"VALUES ({', '.join('%s' for _ in cols)})",
                [self._param(row[c]) for c in cols],
            ).rowcount
        return count

    def update(self, table, pk, rows):
        count = 0
        for row in rows:
            sets = [c for c in row if c not in pk]
            if not sets:
                continue  # nothing to set; not counted
            count += self.conn.execute(
                f"UPDATE {_qi(table)} SET {', '.join(f'{_qi(c)} = %s' for c in sets)} "
                f"WHERE {' AND '.join(f'{_qi(c)} = %s' for c in pk)}",
                [self._param(row[c]) for c in sets] + [self._param(row[c]) for c in pk],
            ).rowcount
        return count


class PostgresWriteAdapter:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def _connect(self):
        import psycopg

        return psycopg.connect(self.dsn)

    @staticmethod
    def _set_timeout(conn) -> None:
        """Bound the current transaction's statements by WRITE_TIMEOUT_SECS."""
        conn.execute(f"SET LOCAL statement_timeout = '{max(1, int(WRITE_TIMEOUT_SECS * 1000))}ms'")

    def check_table(self, table: str) -> None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT c.oid IS NOT NULL,
                  EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0
                          AND NOT a.attisdropped AND a.attgenerated <> ''),
                  EXISTS (SELECT 1 FROM pg_trigger g WHERE g.tgrelid = c.oid AND NOT g.tgisinternal),
                  EXISTS (SELECT 1 FROM pg_constraint k WHERE k.contype = 'f' AND k.confrelid = c.oid
                          AND (k.confupdtype IN ('c', 'n', 'd') OR k.confdeltype IN ('c', 'n', 'd'))),
                  EXISTS (SELECT 1 FROM pg_inherits i WHERE i.inhparent = c.oid) OR c.relkind = 'p'
                FROM (SELECT to_regclass(%s) AS reg) r
                LEFT JOIN pg_class c ON c.oid = r.reg
                """,
                (_qi(table),),
            ).fetchone()
        exists, generated, triggers, cascading, inherited = row
        if not exists:
            raise WriteRejected(f"Table {table} does not exist.", "unsafe_table")
        if generated:
            raise WriteRejected(f"Table {table} has generated columns, which cannot be previewed or reverted.", "unsafe_table")
        if triggers:
            raise WriteRejected(f"Table {table} has triggers, which can change other rows.", "unsafe_table")
        if cascading:
            raise WriteRejected(
                f"Table {table} is referenced by a cascading foreign key, so a write could change other tables.",
                "unsafe_table",
            )
        if inherited:
            raise WriteRejected(f"Table {table} is partitioned or has inheritance children.", "unsafe_table")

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
        self.check_table(stmt.table)
        conn = self._connect()
        try:
            try:
                changes = self._capture(conn, stmt)
                if verify is not None:
                    verify(changes)
            except BaseException:
                with suppress(Exception):
                    conn.rollback()
                raise
            conn.commit() if commit else conn.rollback()
            return changes
        finally:
            conn.close()

    def _capture(self, conn, stmt: WriteStatement) -> list[RowChange]:
        table = stmt.table
        self._set_timeout(conn)
        types = _pg_column_types(conn, table)
        _pg_require_supported_types(table, types)
        norm = _pg_normaliser(types)
        # Take ACCESS EXCLUSIVE up front (what DROP TRIGGER needs) so this transaction never
        # upgrades from CREATE TRIGGER's ShareRowExclusiveLock and cannot deadlock with concurrent
        # RowShareLock -> RowExclusiveLock writers (e.g. revert or external sessions).
        lock_ms = max(1, int(min(PG_LOCK_TIMEOUT_SECS, WRITE_TIMEOUT_SECS) * 1000))
        conn.execute(f"SET LOCAL lock_timeout = '{lock_ms}ms'")
        conn.execute(f"LOCK TABLE {_qi(table)} IN ACCESS EXCLUSIVE MODE")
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
        # The extended protocol (prepare=True) makes the server refuse more than one command.
        conn.execute(_strip_sql(stmt.sql), prepare=True)
        raw = conn.execute("SELECT op, before::text, after::text FROM pg_temp._aw_changes ORDER BY seq").fetchall()
        conn.execute(f"DROP TRIGGER _aw_capture ON {_qi(table)}")
        conn.execute("DROP FUNCTION pg_temp._aw_capture()")
        return _changes_from(raw, norm)

    @contextmanager
    def transaction(self):
        conn = self._connect()
        try:
            try:
                self._set_timeout(conn)
                yield _PgTxn(conn)
            except BaseException:
                with suppress(Exception):
                    conn.rollback()
                raise
            else:
                conn.commit()
        finally:
            conn.close()


def adapter_for(source: DataSource) -> WriteAdapter:
    if demo_copies.is_demo_writable(source):
        return SqliteWriteAdapter(str(demo_copies.copy_path(source)), must_exist=True)
    if source.engine == "sqlite" and source.db_path:
        return SqliteWriteAdapter(str(source.db_path))
    if source.engine == "postgres" and source.dsn:
        return PostgresWriteAdapter(source.dsn)
    raise WriteRejected(f"Writes are not supported for {source.engine} sources.", "read_only")
