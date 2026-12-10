from __future__ import annotations

from pathlib import Path
import shutil

from dbagent.agents.dbtools import DBType, connect_duckdb_readonly, readonly_sql_error
from data.models import DataSource
from data.scope import source_dir
from data.sources_test_write import WRITABLE_PROMPT_RULES, is_writable
from shared.config import LOGS_DIR

from .models import AgentRunConfig, DataSourceSession
from .sql_utils import format_rows


def create_session(source: DataSource, task_id: str, *, workspace_dir: Path | None = None) -> DataSourceSession:
    if source.db_path is None or not source.db_path.exists():
        raise FileNotFoundError(f"DuckDB database file not found for source {source.id}: {source.db_path}")
    # A writable test source is opened in place so writes persist; a temporary session (given a
    # workspace_dir) and every other source work on a per-session copy.
    writable = is_writable(source) and workspace_dir is None
    workspace_dir = workspace_dir or source_dir(source, "logs", LOGS_DIR) / "data_source_sessions" / task_id
    workspace_dir.mkdir(parents=True, exist_ok=True)
    if writable:
        db_path = Path(source.db_path)
        cleanup_paths: list[Path] = []
        prefix = (
            f"DuckDB database: {source.display_name}\n"
            f"DuckDB database path: {db_path}\n"
            "Use this exact db_path when calling DuckDB tools. " + WRITABLE_PROMPT_RULES
        )
    else:
        db_path = workspace_dir / source.db_path.name
        shutil.copy2(source.db_path, db_path)
        cleanup_paths = [db_path]
        prefix = (
            f"DuckDB database: {source.display_name}\n"
            f"DuckDB database path: {db_path}\n"
            "Use this exact db_path when calling DuckDB tools. "
            "Inspect the schema, run read-only checks, validate the final SQL, "
            "and answer with one SQL query."
        )
    return DataSourceSession(
        task_id=task_id,
        source=source,
        workspace_dir=workspace_dir,
        cleanup_paths=cleanup_paths,
        run_config=AgentRunConfig(
            db_type=DBType.DUCKDB,
            db_path=str(db_path),
            prompt_prefix=prefix,
        ),
    )


def execute_final_sql(session: DataSourceSession, sql: str) -> str:
    error = readonly_sql_error(sql, dialect="duckdb", allow_explain=True, allow_introspection=False)
    if error:
        return f"SQL Error: {error}"
    db_path = session.run_config.db_path
    if not db_path:
        return "SQL Error: DuckDB database path was not initialized"
    try:
        with connect_duckdb_readonly(db_path) as conn:
            rows = conn.execute(sql.strip().rstrip(";")).fetchall()
            columns = [description[0] for description in conn.description] if conn.description else []
    except Exception as exc:
        return f"SQL Error: {exc}"
    return format_rows(rows, columns)


def cleanup(session: DataSourceSession) -> None:
    for path in session.cleanup_paths or []:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except Exception:
            pass
