#!/usr/bin/env python3
"""Build the `orders` fixture (30 rows) for writable test sources.

    python tools/write_fixtures/build_orders.py --sqlite /tmp/orders.db
    python tools/write_fixtures/build_orders.py --sqlite /tmp/orders.db \
        --pg-admin-dsn postgresql://postgres:pw@127.0.0.1:5432/orders_test

Re-running drops and recreates the table. With --pg-admin-dsn a `writer` role (LOGIN)
is created that owns `orders`, so the write path can create the audit triggers, and a
`reader` role (LOGIN, SELECT only) for the agent's read tools.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

STATUSES = ["pending", "shipped", "done"]


def rows() -> list[tuple]:
    out = []
    for i in range(1, 31):
        status = STATUSES[i % 3]
        shipped = None if status == "pending" else (datetime(2024, 1, 1) + timedelta(days=i)).strftime("%Y-%m-%d %H:%M:%S")
        note = f"note {i}" if i % 5 == 0 else None
        out.append((i, status, f"{10 + i * 1.25:.2f}", shipped, note))
    return out


def build_sqlite(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.execute("DROP TABLE IF EXISTS orders")
        conn.execute(
            "CREATE TABLE orders (id INTEGER PRIMARY KEY, status TEXT, amount NUMERIC(10,2), "
            "shipped_at TIMESTAMP NULL, note TEXT NULL)"
        )
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?)", rows())
        conn.commit()
    finally:
        conn.close()


def _upsert_role(conn, name: str, password: str) -> None:
    from psycopg import sql

    exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
    verb = "ALTER" if exists else "CREATE"
    conn.execute(
        sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(sql.SQL(verb), sql.Identifier(name), sql.Literal(password))
    )


def build_postgres(admin_dsn: str, writer_password: str, reader_password: str) -> tuple[str, str]:
    """Create/refresh the table, the writer role and the read-only reader role; return their DSNs."""
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        _upsert_role(conn, "writer", writer_password)
        _upsert_role(conn, "reader", reader_password)
        conn.execute("DROP TABLE IF EXISTS orders")
        conn.execute(
            "CREATE TABLE orders (id SERIAL PRIMARY KEY, status TEXT, amount NUMERIC(10,2), "
            "shipped_at TIMESTAMP NULL, note TEXT NULL)"
        )
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO orders VALUES (%s, %s, %s, %s, %s)", rows())
        conn.execute("SELECT setval(pg_get_serial_sequence('orders', 'id'), 30)")
        conn.execute("ALTER TABLE orders OWNER TO writer")
        conn.execute("ALTER SEQUENCE orders_id_seq OWNER TO writer")
        conn.execute("GRANT SELECT ON orders TO reader")
        dbname = conn.execute("SELECT current_database()").fetchone()[0]
        conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO reader").format(sql.Identifier(dbname)))
    info = conninfo_to_dict(admin_dsn)

    def dsn(user: str, password: str) -> str:
        return make_conninfo(host=info.get("host"), port=info.get("port"), dbname=dbname, user=user, password=password)

    return dsn("writer", writer_password), dsn("reader", reader_password)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sqlite", required=True, help="path of the SQLite fixture file to (re)create")
    parser.add_argument("--pg-admin-dsn", help="admin DSN of the Postgres test database")
    parser.add_argument("--writer-password", default="writer-pass", help="password for the Postgres writer role")
    parser.add_argument("--reader-password", default="reader-pass", help="password for the Postgres reader role")
    args = parser.parse_args()

    build_sqlite(args.sqlite)
    print(f"SQLite fixture: {args.sqlite} (30 rows)")
    print(f"  AURIGASQL_TEST_WRITE_SQLITE={args.sqlite}")
    if args.pg_admin_dsn:
        writer_dsn, reader_dsn = build_postgres(args.pg_admin_dsn, args.writer_password, args.reader_password)
        print("Postgres fixture built; table orders owned by role writer, readable by role reader")
        print(f"  AURIGASQL_TEST_WRITE_PG_DSN={writer_dsn}")
        print("  # optional: the agent's read tools connect as the SELECT-only reader role")
        print(f"  AURIGASQL_TEST_WRITE_PG_RO_DSN={reader_dsn}")
    print("  AURIGASQL_ENABLE_TEST_WRITES=true")
    return 0


if __name__ == "__main__":
    sys.exit(main())
