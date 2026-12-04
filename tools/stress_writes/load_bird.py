"""Build the stress-test fixtures from the bundled BIRD SQLite databases.

For each database it writes:
  <out>/sqlite/<db>.sqlite    a byte copy of the bundled file
  <out>/duckdb/<db>.duckdb    the same tables, with primary keys
  Postgres database stress_<db>_orig (when --pg-admin-dsn is given), used as a template
and <out>/fixtures.json, which records each table's primary key and column kinds.

Column types are chosen from the values actually stored, because BIRD's declared SQLite types do not
always hold: only integers -> BIGINT, integers and reals -> DOUBLE, ISO dates under a DATE declaration ->
DATE, anything else -> text (numbers in a mixed column are stored as their text). Foreign keys are not
copied to DuckDB and Postgres: BIRD's data breaks some of them.

    python tools/stress_writes/load_bird.py --out /tmp/stress --pg-admin-dsn postgresql://postgres:pw@host:port/postgres
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BIRD_DIR = REPO / "datasets" / "demo" / "bird" / "databases"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def column_kinds(conn: sqlite3.Connection, table: str) -> list[dict]:
    """Per column: name, declared type and the kind the stored values allow."""
    out = []
    for cid, name, decl, _notnull, _default, pk in conn.execute(f"PRAGMA table_info({qi(table)})"):
        classes = {r[0] for r in conn.execute(f"SELECT DISTINCT typeof({qi(name)}) FROM {qi(table)}")} - {"null"}
        if "blob" in classes:
            kind = "blob"
        elif classes <= {"integer"}:
            kind = "int"
        elif classes <= {"integer", "real"}:
            kind = "float"
        elif classes == {"text"} and (decl or "").upper() == "DATE" and all(
            DATE_RE.match(v) for (v,) in conn.execute(f"SELECT DISTINCT {qi(name)} FROM {qi(table)} WHERE {qi(name)} IS NOT NULL")
        ):
            kind = "date"
        else:
            kind = "text"
        out.append({"name": name, "declared": decl, "kind": kind, "pk": pk})
    return out


def describe(db_path: Path) -> dict:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = {}
        for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            cols = column_kinds(conn, t)
            pk = [c["name"] for c in sorted((c for c in cols if c["pk"]), key=lambda c: c["pk"])]
            rows = conn.execute(f"SELECT count(*) FROM {qi(t)}").fetchone()[0]
            tables[t] = {"pk": pk, "rows": rows, "columns": [{k: c[k] for k in ("name", "declared", "kind")} for c in cols]}
        return tables
    finally:
        conn.close()


SQL_TYPES = {
    "duckdb": {"int": "BIGINT", "float": "DOUBLE", "date": "DATE", "text": "VARCHAR"},
    "postgres": {"int": "BIGINT", "float": "DOUBLE PRECISION", "date": "DATE", "text": "TEXT"},
}


def create_sql(engine: str, table: str, meta: dict, with_pk: bool = True) -> str:
    cols = [f"{qi(c['name'])} {SQL_TYPES[engine][c['kind']]}" for c in meta["columns"]]
    if meta["pk"] and with_pk:
        cols.append(f"PRIMARY KEY ({', '.join(qi(c) for c in meta['pk'])})")
    return f"CREATE TABLE {qi(table)} ({', '.join(cols)})"


def converted_rows(db_path: Path, table: str, meta: dict):
    """Rows with each value in its column's kind (text columns get numbers as text)."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    kinds = [c["kind"] for c in meta["columns"]]
    try:
        cur = conn.execute(f"SELECT * FROM {qi(table)}")
        for row in cur:
            yield [
                None if v is None
                else (repr(v) if isinstance(v, float) else str(v)) if k == "text"
                else float(v) if k == "float"
                else v
                for v, k in zip(row, kinds)
            ]
    finally:
        conn.close()


def load_duckdb(src: Path, dst: Path, tables: dict) -> None:
    import duckdb

    dst.unlink(missing_ok=True)
    with duckdb.connect(str(dst)) as conn, tempfile.TemporaryDirectory() as tmp:
        for t, meta in tables.items():
            if any(c["kind"] == "blob" for c in meta["columns"]):
                continue
            # Load without the key first, then add it with ALTER: much faster than inserting into an index.
            conn.execute(create_sql("duckdb", t, meta, with_pk=False))
            path = Path(tmp) / "rows.csv"
            with path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh, quoting=csv.QUOTE_NOTNULL, lineterminator="\n")
                for row in converted_rows(src, t, meta):
                    writer.writerow(row)
            conn.execute(
                f"COPY {qi(t)} FROM '{path}' (FORMAT csv, HEADER false, QUOTE '\"', ESCAPE '\"', "
                "ALLOW_QUOTED_NULLS false)"
            )
            if meta["pk"]:
                # DuckDB cannot add a primary key with ALTER: rebuild the table under the key.
                conn.execute(f"ALTER TABLE {qi(t)} RENAME TO _stress_load")
                conn.execute(create_sql("duckdb", t, meta))
                conn.execute(f"INSERT INTO {qi(t)} SELECT * FROM _stress_load")
                conn.execute("DROP TABLE _stress_load")
        conn.execute("CHECKPOINT")


def load_postgres(src: Path, admin_dsn: str, dbname: str, tables: dict) -> None:
    import psycopg
    from psycopg.conninfo import make_conninfo

    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {qi(dbname)} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {qi(dbname)}")
    with psycopg.connect(make_conninfo(admin_dsn, dbname=dbname)) as conn:
        for t, meta in tables.items():
            if any(c["kind"] == "blob" for c in meta["columns"]):
                continue
            conn.execute(create_sql("postgres", t, meta, with_pk=False))
            cols = ", ".join(qi(c["name"]) for c in meta["columns"])
            with conn.cursor().copy(f"COPY {qi(t)} ({cols}) FROM STDIN") as cp:
                for row in converted_rows(src, t, meta):
                    cp.write_row(row)
            if meta["pk"]:
                conn.execute(f"ALTER TABLE {qi(t)} ADD PRIMARY KEY ({', '.join(qi(c) for c in meta['pk'])})")
        conn.commit()
        conn.execute("ANALYZE")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--pg-admin-dsn", help="admin DSN; the stress_<db>_orig databases are (re)created")
    ap.add_argument("--db", action="append", help="only these BIRD databases (default: all)")
    args = ap.parse_args(argv)

    dbs = args.db or sorted(p.stem for p in BIRD_DIR.glob("*.sqlite"))
    (args.out / "sqlite").mkdir(parents=True, exist_ok=True)
    (args.out / "duckdb").mkdir(parents=True, exist_ok=True)
    fixtures = {"dbs": {}, "pg_admin_dsn_set": bool(args.pg_admin_dsn)}
    for db in dbs:
        src = BIRD_DIR / f"{db}.sqlite"
        tables = describe(src)
        shutil.copy2(src, args.out / "sqlite" / f"{db}.sqlite")
        print(f"[{db}] duckdb ...", flush=True)
        load_duckdb(src, args.out / "duckdb" / f"{db}.duckdb", tables)
        if args.pg_admin_dsn:
            print(f"[{db}] postgres ...", flush=True)
            load_postgres(src, args.pg_admin_dsn, f"stress_{db}_orig", tables)
        fixtures["dbs"][db] = {"tables": tables}
    (args.out / "fixtures.json").write_text(json.dumps(fixtures, indent=1), encoding="utf-8")
    print(f"wrote {args.out / 'fixtures.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
