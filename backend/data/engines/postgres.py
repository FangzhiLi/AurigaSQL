from __future__ import annotations

from pathlib import Path
from dbagent.agents.dbtools import DBType, single_statement_error
from data.connections.validation import postgres_read_only_dsn
from data.models import DataSource
from data.scope import source_dir
from data.sources_test_write import WRITABLE_PROMPT_RULES, is_writable
from shared.config import LOGS_DIR

from .models import AgentRunConfig, DataSourceSession
from .sql_utils import ensure_readonly_sql, format_rows


def create_session(source: DataSource, task_id: str, *, workspace_dir: Path | None = None) -> DataSourceSession:
    if source.source_type not in {"user_connection", "test_write"}:
        raise ValueError(f"Postgres sources must be user connections or test-write sources: {source.id}")
    return _create_user_connection_session(source, task_id, workspace_dir)


def execute_final_sql(session: DataSourceSession, sql: str) -> str:
    return _execute_user_connection_sql(session, sql)


def cleanup(session: DataSourceSession) -> None:
    return


def _create_user_connection_session(source: DataSource, task_id: str, workspace_dir: Path | None) -> DataSourceSession:
    if not source.dsn:
        raise ValueError(f"Postgres user connection has no DSN: {source.id}")
    # A temporary session (given a workspace_dir) is never writable.
    writable = is_writable(source) and workspace_dir is None
    workspace_dir = workspace_dir or source_dir(source, "logs", LOGS_DIR) / "data_source_sessions" / task_id
    workspace_dir.mkdir(parents=True, exist_ok=True)
    if writable:
        prefix = (
            f"PostgreSQL database: {source.display_name}\n"
            "This is a test PostgreSQL database. Use the PostgreSQL tools to inspect the schema. "
            + WRITABLE_PROMPT_RULES
        )
    else:
        prefix = (
            f"PostgreSQL database: {source.display_name}\n"
            "This is a user-provided PostgreSQL connection. Treat it as read-only. "
            "Use the PostgreSQL tools to inspect schema, run read-only checks, "
            "validate the final SQL, and answer with one SQL query."
        )
    return DataSourceSession(
        task_id=task_id,
        source=source,
        workspace_dir=workspace_dir,
        run_config=AgentRunConfig(
            db_type=DBType.POSTGRES,
            # The agent's tools and the final SQL run read-only. A writable source writes only
            # through the write path (adapter_for), which uses source.dsn.
            db_path=postgres_read_only_dsn(source.agent_dsn or source.dsn),
            prompt_prefix=prefix,
        ),
    )


def _execute_user_connection_sql(session: DataSourceSession, sql: str) -> str:
    ok, error = ensure_readonly_sql(sql)
    if not ok:
        return f"SQL Error: {error}"
    statement_error = single_statement_error(sql)
    if statement_error:
        return f"SQL Error: {statement_error}"
    dsn = session.run_config.db_path
    if not dsn:
        return "SQL Error: Postgres connection was not initialized"
    try:
        try:
            import psycopg

            with psycopg.connect(dsn, connect_timeout=10) as conn:
                conn.autocommit = True
                with conn.cursor() as cur:
                    cur.execute("BEGIN READ ONLY")
                    try:
                        cur.execute("SET LOCAL statement_timeout = '60s'")
                        cur.execute(sql.strip().rstrip(";"))
                        columns = [description[0] for description in cur.description] if cur.description else []
                        rows = cur.fetchmany(101) if cur.description else []
                    finally:
                        cur.execute("ROLLBACK")
        except ModuleNotFoundError:
            import psycopg2

            conn = psycopg2.connect(dsn, connect_timeout=10)
            conn.autocommit = True
            try:
                with conn.cursor() as cur:
                    cur.execute("BEGIN READ ONLY")
                    try:
                        cur.execute("SET LOCAL statement_timeout = '60s'")
                        cur.execute(sql.strip().rstrip(";"))
                        columns = [description[0] for description in cur.description] if cur.description else []
                        rows = cur.fetchmany(101) if cur.description else []
                    finally:
                        cur.execute("ROLLBACK")
            finally:
                conn.close()
    except Exception as exc:
        return f"SQL Error: {exc}"
    return format_rows(rows[:100], columns)
