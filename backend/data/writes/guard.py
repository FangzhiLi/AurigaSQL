"""Validate that a SQL string is exactly one single-table INSERT/UPDATE/DELETE."""

from dataclasses import dataclass
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

Dialect = Literal["sqlite", "postgres"]

_KINDS = {exp.Insert: "insert", exp.Update: "update", exp.Delete: "delete"}


class WriteRejected(Exception):
    """The statement is not an allowed write; str(e) is a user-readable reason."""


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
        parsed = [e for e in sqlglot.parse(sql, read=dialect) if e is not None]
    except SqlglotError as exc:
        raise WriteRejected(f"Could not parse the statement: {exc}") from exc

    if len(parsed) != 1:
        raise WriteRejected("Exactly one statement is allowed.")
    stmt = parsed[0]

    kind = _KINDS.get(type(stmt))
    if kind is None:
        raise WriteRejected("Only INSERT, UPDATE and DELETE statements are allowed.")

    tables = {_table_name(t) for t in stmt.find_all(exp.Table)}
    target = stmt.this.this if isinstance(stmt.this, exp.Schema) else stmt.this
    if not isinstance(target, exp.Table):
        raise WriteRejected("Could not determine the target table.")
    name = _table_name(target)
    if tables != {name}:
        raise WriteRejected("Statements may only touch a single table.")

    if kind == "update":
        columns = tuple(
            e.this.name for e in stmt.expressions if isinstance(e, exp.EQ)
        )
    elif kind == "insert" and isinstance(stmt.this, exp.Schema):
        columns = tuple(c.name for c in stmt.this.expressions)
    else:
        columns = ()

    return WriteStatement(kind, name, columns, sql)
