"""Schema text for DuckDB, Postgres and MySQL sources, as CREATE TABLE statements.

The schema preview parses CREATE TABLE text for PRIMARY KEY and FOREIGN KEY clauses
(SQLite already stores its DDL that way). Building the same text from the catalog
lets the preview show real keys for the other engines instead of guessing relations
from column names.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

ColumnRow = tuple[str, str, str, str]  # schema, table, column, type
KeyRow = tuple[str, str, str]  # schema, table, column (in key order)
ForeignKeyRow = tuple[str, str, str, str, str, str, str]
# schema, table, constraint, column, referenced schema, referenced table, referenced column

MAX_COLUMNS = 2000

_PLAIN_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _ident(name: str) -> str:
    return name if _PLAIN_IDENT.match(name) else '"' + name.replace('"', '""') + '"'


def _table_ref(schema: str, table: str, default_schema: str) -> str:
    if schema == default_schema:
        return _ident(table)
    return f"{_ident(schema)}.{_ident(table)}"


def schema_ddl(
    *,
    columns: Iterable[ColumnRow],
    primary_keys: Iterable[KeyRow],
    foreign_keys: Iterable[ForeignKeyRow],
    default_schema: str,
) -> str:
    tables: dict[tuple[str, str], list[str]] = {}
    for schema, table, column, data_type in columns:
        tables.setdefault((schema, table), []).append(f"{_ident(column)} {data_type}")

    pk: dict[tuple[str, str], list[str]] = {}
    for schema, table, column in primary_keys:
        pk.setdefault((schema, table), []).append(_ident(column))

    fks: dict[tuple[str, str, str], tuple[list[str], tuple[str, str], list[str]]] = {}
    for schema, table, name, column, ref_schema, ref_table, ref_column in foreign_keys:
        cols, _, ref_cols = fks.setdefault((schema, table, name), ([], (ref_schema, ref_table), []))
        cols.append(_ident(column))
        ref_cols.append(_ident(ref_column))

    statements: list[str] = []
    for key, entries in tables.items():
        body = list(entries)
        if key in pk:
            body.append(f"PRIMARY KEY ({', '.join(pk[key])})")
        for (schema, table, _name), (cols, (ref_schema, ref_table), ref_cols) in fks.items():
            if (schema, table) == key:
                ref = _table_ref(ref_schema, ref_table, default_schema)
                body.append(f"FOREIGN KEY ({', '.join(cols)}) REFERENCES {ref}({', '.join(ref_cols)})")
        name = _table_ref(key[0], key[1], default_schema)
        statements.append(f"CREATE TABLE {name} (\n  " + ",\n  ".join(body) + "\n);")
    return "\n\n".join(statements)


def _fetch(conn: Any, sql: str) -> list[tuple]:
    cur = conn.cursor()
    try:
        cur.execute(sql)
        return [tuple(row) for row in cur.fetchall()]
    finally:
        cur.close()


def duckdb_schema_text(conn: Any) -> str:
    columns = conn.execute(f"""
        SELECT table_schema, table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema NOT IN ('information_schema', 'pg_catalog', 'pg_toast')
        ORDER BY table_schema, table_name, ordinal_position
        LIMIT {MAX_COLUMNS}
    """).fetchall()
    constraints = conn.execute("""
        SELECT schema_name, table_name, constraint_type, constraint_index,
               constraint_column_names, referenced_table, referenced_column_names
        FROM duckdb_constraints()
        WHERE constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY')
        ORDER BY schema_name, table_name, constraint_index
    """).fetchall()
    primary_keys: list[KeyRow] = []
    foreign_keys: list[ForeignKeyRow] = []
    for schema, table, kind, index, cols, ref_table, ref_cols in constraints:
        if kind == "PRIMARY KEY":
            primary_keys.extend((schema, table, col) for col in cols)
        else:
            # duckdb_constraints() names the referenced table without a schema; DuckDB
            # foreign keys must point into the same schema.
            foreign_keys.extend(
                (schema, table, f"fk{index}", col, schema, ref_table, ref_col)
                for col, ref_col in zip(cols, ref_cols)
            )
    default = conn.execute("SELECT current_schema()").fetchone()[0]
    return schema_ddl(columns=columns, primary_keys=primary_keys, foreign_keys=foreign_keys, default_schema=default)


_PG_SYSTEM_SCHEMAS = "('information_schema', 'pg_catalog', 'pg_toast')"


def postgres_schema_text(conn: Any) -> str:
    columns = _fetch(conn, f"""
        SELECT table_schema, table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema NOT IN {_PG_SYSTEM_SCHEMAS}
        ORDER BY table_schema, table_name, ordinal_position
        LIMIT {MAX_COLUMNS}
    """)
    primary_keys = _fetch(conn, f"""
        SELECT n.nspname, c.relname, a.attname
        FROM pg_constraint con
        JOIN pg_class c ON c.oid = con.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        CROSS JOIN LATERAL unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord)
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum
        WHERE con.contype = 'p' AND n.nspname NOT IN {_PG_SYSTEM_SCHEMAS}
        ORDER BY n.nspname, c.relname, k.ord
    """)
    foreign_keys = _fetch(conn, f"""
        SELECT n.nspname, c.relname, con.conname, a.attname, fn.nspname, fc.relname, fa.attname
        FROM pg_constraint con
        JOIN pg_class c ON c.oid = con.conrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_class fc ON fc.oid = con.confrelid
        JOIN pg_namespace fn ON fn.oid = fc.relnamespace
        CROSS JOIN LATERAL unnest(con.conkey, con.confkey) WITH ORDINALITY AS k(attnum, fattnum, ord)
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum
        JOIN pg_attribute fa ON fa.attrelid = fc.oid AND fa.attnum = k.fattnum
        WHERE con.contype = 'f' AND n.nspname NOT IN {_PG_SYSTEM_SCHEMAS}
        ORDER BY n.nspname, c.relname, con.conname, k.ord
    """)
    return schema_ddl(columns=columns, primary_keys=primary_keys, foreign_keys=foreign_keys, default_schema="public")


def mysql_schema_text(conn: Any) -> str:
    columns = _fetch(conn, f"""
        SELECT table_schema, table_name, column_name, column_type
        FROM information_schema.columns
        WHERE table_schema = DATABASE()
        ORDER BY table_schema, table_name, ordinal_position
        LIMIT {MAX_COLUMNS}
    """)
    keys = _fetch(conn, """
        SELECT table_schema, table_name, constraint_name, column_name,
               referenced_table_schema, referenced_table_name, referenced_column_name
        FROM information_schema.key_column_usage
        WHERE table_schema = DATABASE()
          AND (constraint_name = 'PRIMARY' OR referenced_table_name IS NOT NULL)
        ORDER BY table_schema, table_name, constraint_name, ordinal_position
    """)
    primary_keys = [(s, t, col) for s, t, name, col, _rs, _rt, _rc in keys if name == "PRIMARY"]
    foreign_keys = [row for row in keys if row[2] != "PRIMARY"]
    default = columns[0][0] if columns else ""
    return schema_ddl(columns=columns, primary_keys=primary_keys, foreign_keys=foreign_keys, default_schema=default)
