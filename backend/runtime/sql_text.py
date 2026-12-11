"""Telling SQL from a sentence that only starts like it."""

import sqlglot


def is_sql(text: str) -> bool:
    """False for prose such as "with anything else" or "Select query result, not a write operation."."""
    for dialect in ("sqlite", "postgres", "mysql", "duckdb"):
        try:
            if any(sqlglot.parse(text, read=dialect)):
                return True
        except sqlglot.errors.SqlglotError:
            continue
    return False
