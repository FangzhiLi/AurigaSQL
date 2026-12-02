from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from data.models import DataSource
from data.sources_test_write import is_writable

from .models import DataSourceSession


def create_data_session(source: DataSource, task_id: str, *, temporary: bool = False) -> DataSourceSession:
    if not source.ready:
        raise ValueError(source.reason or f"Data source is not ready: {source.id}")
    if source.engine == "postgres":
        from . import postgres as engine
    elif source.engine == "mysql":
        from . import mysql as engine
    elif source.engine == "sqlite":
        from . import sqlite as engine
    elif source.engine == "duckdb":
        from . import duckdb as engine
    else:
        raise ValueError(f"Unsupported data engine: {source.engine}")

    if not temporary:
        session = engine.create_session(source, task_id)
        session.writable = is_writable(source)
        return session

    workspace = TemporaryDirectory(prefix="aurigasql-temporary-")
    try:
        session = engine.create_session(source, task_id, workspace_dir=Path(workspace.name))
    except Exception:
        workspace.cleanup()
        raise
    session.temporary_workspace = workspace
    return session


def execute_final_sql(session: DataSourceSession, sql: str) -> str:
    if session.source.engine == "postgres":
        from . import postgres

        return postgres.execute_final_sql(session, sql)
    if session.source.engine == "mysql":
        from . import mysql

        return mysql.execute_final_sql(session, sql)
    if session.source.engine == "sqlite":
        from . import sqlite

        return sqlite.execute_final_sql(session, sql)
    if session.source.engine == "duckdb":
        from . import duckdb

        return duckdb.execute_final_sql(session, sql)
    return f"SQL Error: Unsupported data engine: {session.source.engine}"


def cleanup_data_session(session: DataSourceSession) -> None:
    if session.temporary_workspace is not None:
        session.temporary_workspace.cleanup()
        return
    if session.source.engine == "postgres":
        from . import postgres

        postgres.cleanup(session)
    elif session.source.engine == "mysql":
        from . import mysql

        mysql.cleanup(session)
    elif session.source.engine == "sqlite":
        from . import sqlite

        sqlite.cleanup(session)
    elif session.source.engine == "duckdb":
        from . import duckdb

        duckdb.cleanup(session)
