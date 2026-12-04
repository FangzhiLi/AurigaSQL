"""Env-defined writable test sources.

Exactly one SQLite file, one DuckDB file and one Postgres database can be made writable
for the AI agent, and only while ``AURIGASQL_ENABLE_TEST_WRITES=true``. Bundled demo SQLite
databases are writable through per-user copies (see ``demo_copies``); every other
source stays read-only.
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import demo_copies
from .models import DataSource

SQLITE_ID = "test-write:sqlite"
DUCKDB_ID = "test-write:duckdb"
POSTGRES_ID = "test-write:postgres"
SOURCE_GROUP = "test_write"
SUFFIX = " · test, writable"

WRITABLE_PROMPT_RULES = (
    "This database is writable. Inspect the schema and validate your SQL first. "
    "Data changes are allowed ONLY through the write_data tool, never in the final SQL. "
    "After a write is applied the app shows the changed rows: don't SELECT them; finish with one short sentence, "
    "or propose the next write if the request needs one. Never split one change into several writes to get "
    "around the row limit; if it changes too many rows, say so. "
    "If you cannot do what the user asked, say why in one short sentence a non-technical user understands "
    "— don't mention tool names or SQL keywords."
)


def _enabled() -> bool:
    return os.environ.get("AURIGASQL_ENABLE_TEST_WRITES") == "true"


def _pg_dbname(dsn: str) -> str:
    if "://" in dsn:
        name = unquote(urlsplit(dsn).path.lstrip("/"))
    else:
        name = next((p.split("=", 1)[1] for p in dsn.split() if p.startswith("dbname=")), "")
    return name or "postgres"


def list_test_write_sources() -> list[DataSource]:
    if not _enabled():
        return []
    sources: list[DataSource] = []
    sqlite_path = os.environ.get("AURIGASQL_TEST_WRITE_SQLITE")
    if sqlite_path and Path(sqlite_path).is_file():
        path = Path(sqlite_path)
        name = os.environ.get("AURIGASQL_TEST_WRITE_LABEL") or f"{path.stem}{SUFFIX}"
        sources.append(DataSource(
            id=SQLITE_ID, source_group=SOURCE_GROUP, engine="sqlite", display_name=name, ready=True,
            source_type="test_write", database=path.stem, db_path=path,
        ))
    duckdb_path = os.environ.get("AURIGASQL_TEST_WRITE_DUCKDB")
    if duckdb_path and Path(duckdb_path).is_file():
        path = Path(duckdb_path)
        sources.append(DataSource(
            id=DUCKDB_ID, source_group=SOURCE_GROUP, engine="duckdb", display_name=f"{path.stem}{SUFFIX}", ready=True,
            source_type="test_write", database=path.stem, db_path=path,
        ))
    dsn = os.environ.get("AURIGASQL_TEST_WRITE_PG_DSN")
    if dsn:
        dbname = _pg_dbname(dsn)
        sources.append(DataSource(
            id=POSTGRES_ID, source_group=SOURCE_GROUP, engine="postgres",
            display_name=f"{dbname}{SUFFIX}", ready=True, source_type="test_write",
            database=dbname, dsn=dsn, agent_dsn=os.environ.get("AURIGASQL_TEST_WRITE_PG_RO_DSN") or None,
        ))
    return sources


def is_writable(source: DataSource) -> bool:
    return (_enabled() and source.source_type == "test_write") or demo_copies.is_demo_writable(source)
