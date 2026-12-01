"""Read-only SQLite context, compatible with the XiYan M-Schema text format.

Only live schema, sample rows, and adjacent public database_description CSVs
are read. Benchmark questions, reference SQL, and previous answers are not inputs.
"""
from __future__ import annotations

import csv
import io
import logging
import time
from pathlib import Path

from dbagent.agents.dbtools import _connect_readonly

logger = logging.getLogger(__name__)


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _description_rows(path: Path) -> dict[str, dict[str, str]]:
    if not path.is_file():
        return {}
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    descriptions = {}
    for row in csv.DictReader(io.StringIO(text)):
        clean = {
            key.strip().lower(): " ".join(value.split())
            for key, value in row.items()
            if key and isinstance(value, str)
        }
        name = clean.get("original_column_name") or clean.get("column_name")
        if name:
            descriptions[name.casefold()] = clean
    return descriptions


def _format_examples(values: list, sql_type: str, limit: int) -> list[str]:
    if any("http://" in str(value) or "https://" in str(value) for value in values):
        return []
    examples = [str(value) for value in values if value is not None and str(value)][:limit]
    if sql_type in ("DATE", "TIME", "DATETIME", "TIMESTAMP"):
        return examples[:1]
    if any(len(value) > 100 for value in examples):
        return []
    if any(len(value) > 50 for value in examples):
        return examples[:1]
    return examples


def build_schema_context(db_path: str, *, sample_rows: int = 3) -> str:
    """Render every user table/view with descriptions, examples, and key links.

    The original SQL identifiers are retained. CSV metadata enriches their
    descriptions; it never renames columns or supplies a query answer.
    """
    if not 0 <= sample_rows <= 10:
        raise ValueError("sample_rows must be between 0 and 10")
    path = Path(db_path)
    output = [f"【DB_ID】 {path.stem}", "【Schema】"]
    foreign_keys = []
    conn = _connect_readonly(db_path)
    deadline = time.monotonic() + 30
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    try:
        objects = conn.execute(
            "SELECT name, type, sql FROM sqlite_master "
            "WHERE type IN ('table', 'view') AND substr(name, 1, 7) != 'sqlite_' "
            "ORDER BY name"
        ).fetchall()
        columns_by_table = {}
        for table, kind, ddl in objects:
            columns_by_table[table] = [
                col for col in conn.execute(f"PRAGMA table_xinfo({_quote(table)})")
                if col[6] != 1  # Keep generated columns, omit virtual-table internals.
            ]
        table_by_ci = {name.casefold(): name for name in columns_by_table}
        description_dir = path.parent / "database_description"
        for table, kind, _ in objects:
            field_lines = []
            columns = columns_by_table[table]
            descriptions = _description_rows(description_dir / f"{table}.csv")
            rows = []
            if sample_rows and columns:
                try:
                    selected = ", ".join(_quote(col[1]) for col in columns)
                    rows = conn.execute(
                        f"SELECT {selected} FROM {_quote(table)} LIMIT ?", (sample_rows,)
                    ).fetchall()
                except Exception as exc:
                    # A broken view must not hide its schema or other tables.
                    logger.warning("schema_samples_unavailable table=%s error=%s", table, exc)
            for position, col in enumerate(columns):
                _, name, sql_type, not_null, default, primary_key, _ = col
                description = descriptions.get(name.casefold(), {})
                label = description.get("column_name", "")
                comment = description.get("column_description", "")
                if label and label.casefold() not in (name.casefold(), comment.casefold()):
                    comment = f"{label}; {comment}".strip("; ")
                examples = []
                for row in rows:
                    value = row[position]
                    if value is None or isinstance(value, (bytes, bytearray, memoryview)):
                        continue
                    if isinstance(value, str):
                        value = value.replace("\r", " ").replace("\n", " ")[:120]
                    if value not in examples:
                        examples.append(value)
                field_type = (sql_type or "UNKNOWN").split("(")[0]
                parts = [f"{name}:{field_type.upper()}"]
                if comment:
                    parts.append(comment.strip())
                if primary_key:
                    parts.append("Primary Key")
                rendered_examples = _format_examples(examples, field_type, sample_rows)
                if rendered_examples:
                    parts.append(f"Examples: [{', '.join(rendered_examples)}]")
                if description.get("value_description"):
                    parts.append(description["value_description"].replace("\n", ""))
                field_lines.append(f"({', '.join(parts)})")
            output.extend([f"# Table: {table}", "[", ",\n".join(field_lines), "]"])
            if kind == "table":
                for fk in conn.execute(f"PRAGMA foreign_key_list({_quote(table)})"):
                    _, sequence, target, source_col, target_col, *_ = fk
                    target = table_by_ci.get(target.casefold())
                    if target is None:
                        continue
                    if target_col is None:
                        primary = sorted(
                            (c for c in columns_by_table.get(target, []) if c[5]),
                            key=lambda c: c[5],
                        )
                        target_col = primary[sequence][1] if sequence < len(primary) else None
                    if target_col is not None:
                        foreign_keys.append((table, source_col, target, target_col))
        if foreign_keys:
            output.append("【Foreign keys】")
            output.extend(
                f"{table}.{source}={target}.{column}"
                for table, source, target, column in foreign_keys
                if target in columns_by_table
            )
        return "\n".join(output)
    finally:
        conn.close()


# Compatibility with the original schema-context experiment.
build_sqlite_mschema = build_schema_context
