"""Validate that a SQL string is exactly one single-table INSERT/UPDATE/DELETE."""

from dataclasses import dataclass
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

Dialect = Literal["sqlite", "postgres", "duckdb"]

_KINDS = {exp.Insert: "insert", exp.Update: "update", exp.Delete: "delete"}


class WriteRejected(Exception):
    """The statement is not an allowed write; str(e) is the technical reason for the agent.

    `category` is the user-facing class of refusal (the UI maps it to a fixed note).
    """

    def __init__(self, message: str, category: str = "unsupported", *, rows: int | None = None, limit: int | None = None):
        super().__init__(message)
        self.category = category
        self.rows = rows
        self.limit = limit


@dataclass(frozen=True)
class WriteStatement:
    kind: Literal["insert", "update", "delete"]
    table: str
    set_columns: tuple[str, ...]
    sql: str


def _table_name(table: exp.Table) -> str:
    ident = table.this
    name = ident.name
    quoted = isinstance(ident, exp.Identifier) and bool(ident.args.get("quoted"))
    return name if quoted else name.lower()


def parse_write_statement(sql: str, dialect: Dialect) -> WriteStatement:
    try:
        parsed = [e for e in sqlglot.parse(sql, read=dialect) if e is not None and not isinstance(e, exp.Semicolon)]
    except SqlglotError as exc:
        raise WriteRejected(f"Could not parse the statement: {exc}", "unsupported") from exc

    if len(parsed) != 1:
        raise WriteRejected("Exactly one statement is allowed.", "unsupported")
    stmt = parsed[0]

    kind = _KINDS.get(type(stmt))
    if kind is None:
        raise WriteRejected("Only INSERT, UPDATE and DELETE statements are allowed.", "unsupported")

    if any(t.args.get("db") or t.args.get("catalog") for t in stmt.find_all(exp.Table)):
        raise WriteRejected("Schema-qualified table names are not allowed; use the bare table name.", "unsupported")
    if kind == "insert" and (stmt.args.get("conflict") or stmt.args.get("alternative")):
        raise WriteRejected(
            "Upserts (ON CONFLICT, INSERT OR REPLACE/IGNORE) are not allowed; use a plain INSERT.",
            "unsupported",
        )

    if kind == "insert" and stmt.expression is not None and not isinstance(stmt.expression, exp.Values):
        raise WriteRejected("INSERT ... SELECT is not allowed; list the rows with VALUES.", "unsupported")

    tables = {_table_name(t) for t in stmt.find_all(exp.Table)}
    target = stmt.this.this if isinstance(stmt.this, exp.Schema) else stmt.this
    if not isinstance(target, exp.Table):
        raise WriteRejected("Could not determine the target table.", "unsupported")
    name = _table_name(target)
    if tables != {name}:
        raise WriteRejected("Statements may only touch a single table.", "unsupported")

    if kind == "update":
        columns = tuple(
            col.name
            for e in stmt.expressions
            if isinstance(e, exp.EQ)
            for col in (e.this.expressions if isinstance(e.this, exp.Tuple) else [e.this])
        )
    elif kind == "insert" and isinstance(stmt.this, exp.Schema):
        columns = tuple(c.name for c in stmt.this.expressions)
    else:
        columns = ()

    return WriteStatement(kind, name, columns, sql)
