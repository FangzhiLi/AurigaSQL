from __future__ import annotations

import json
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from dbagent.agents.dbtools import DBType, connect_sqlite_readonly, readonly_sql_error
from data import demo_copies
from data.models import DataSource
from data.scope import source_dir, source_key
from data.sources_test_write import WRITABLE_PROMPT_RULES, is_writable
from shared.config import LOGS_DIR

from .models import AgentRunConfig, DataSourceSession
from .sql_utils import format_rows

SQL_TIMEOUT_SECS = 60


def _load_knowledge(source: DataSource) -> tuple[list[dict] | None, dict[str, str] | None]:
    kb_entries = None
    column_meanings = None
    if source.knowledge_path is not None:
        kb_entries = []
        with source.knowledge_path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    item = json.loads(line)
                    if isinstance(item, dict):
                        kb_entries.append(item)
    if source.column_meanings_path is not None:
        payload = json.loads(source.column_meanings_path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"Column meanings must be a JSON object: {source.column_meanings_path}")
        column_meanings = {str(key): str(value) for key, value in payload.items()}
    return kb_entries, column_meanings


def _copy_for_session(source: DataSource, target: Path) -> None:
    """Per-session copy; a demo source's temporary chat sees the user's copy when one exists."""
    if demo_copies.is_demo_writable(source):
        from data.writes.service import source_lock  # local: data.writes.* import the engines

        with source_lock(source_key(source)):  # a concurrent apply cannot tear the copy
            users_copy = demo_copies.copy_path(source)
            if users_copy.exists() and users_copy.stat().st_size > 0:
                shutil.copy2(users_copy, target)
                return
    shutil.copy2(source.db_path, target)


def create_session(
    source: DataSource, task_id: str, *, workspace_dir: Path | None = None, temporary: bool = False
) -> DataSourceSession:
    if source.db_path is None or not source.db_path.exists():
        raise FileNotFoundError(f"SQLite database file not found for source {source.id}: {source.db_path}")
    temporary = temporary or workspace_dir is not None
    workspace_dir = workspace_dir or source_dir(source, "logs", LOGS_DIR) / "data_source_sessions" / task_id
    workspace_dir.mkdir(parents=True, exist_ok=True)
    kb_entries, column_meanings = _load_knowledge(source)
    # Demo sources use their shared per-user copy and test-write sources are opened in place, so writes persist; temporary sessions
    # (always given a workspace_dir) and every other source work on a copy.
    if is_writable(source) and not temporary:
        if demo_copies.is_demo_writable(source):
            from data.writes.demo import open_demo_copy  # local: data.writes.* import the engines

            db_path = open_demo_copy(source).path
        else:
            db_path = Path(source.db_path)
        cleanup_paths: list[Path] = []
        prefix = (
            f"SQLite database: {source.display_name}\n"
            f"SQLite database path: {db_path}\n"
            "Use this exact db_path when calling SQLite tools. " + WRITABLE_PROMPT_RULES
        )
    else:
        db_path = workspace_dir / source.db_path.name
        _copy_for_session(source, db_path)
        cleanup_paths = [db_path]
        prefix = (
            f"SQLite database: {source.display_name}\n"
            f"SQLite database path: {db_path}\n"
            "Use this exact db_path when calling SQLite tools. "
            "Inspect the schema, run read-only checks, validate the final SQL, "
            "and answer with one SQL query."
        )
    return DataSourceSession(
        task_id=task_id,
        source=source,
        workspace_dir=workspace_dir,
        cleanup_paths=cleanup_paths,
        run_config=AgentRunConfig(
            db_type=DBType.SQLITE,
            db_path=str(db_path),
            prompt_prefix=prefix,
            kb_entries=kb_entries,
            column_meanings=column_meanings,
        ),
    )


def execute_final_sql(session: DataSourceSession, sql: str) -> str:
    error = readonly_sql_error(sql, dialect="sqlite", allow_explain=True, allow_introspection=False)
    if error:
        return f"SQL Error: {error}"
    db_path = session.run_config.db_path
    if not db_path:
        return "SQL Error: SQLite database path was not initialized"
    try:
        with closing(_connect_readonly(Path(db_path))) as conn:
            columns, rows = _execute_with_timeout(conn, sql)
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


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    return connect_sqlite_readonly(db_path)


def _execute_with_timeout(conn: sqlite3.Connection, sql: str) -> tuple[list[str], list[tuple]]:
    deadline = time.monotonic() + SQL_TIMEOUT_SECS

    def progress_handler() -> int:
        return 1 if time.monotonic() >= deadline else 0

    conn.set_progress_handler(progress_handler, 10000)
    try:
        cursor = conn.cursor()
        cursor.execute(sql.strip().rstrip(";"))
        columns = [description[0] for description in cursor.description] if cursor.description else []
        rows = cursor.fetchall() if cursor.description else []
        return columns, rows
    finally:
        conn.set_progress_handler(None, 0)
