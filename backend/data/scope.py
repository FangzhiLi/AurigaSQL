"""Whose copy of a data source this is.

Demo databases have the same id for everyone, so locks, caches and files that belong to a
source are keyed by its owner as well. Without multi-user mode a source has no owner, and
the key is its id and the folders are the app's own.
"""

from __future__ import annotations

from pathlib import Path

from data.models import DataSource
from shared.users import MissingUserError, multi_user_enabled


def _owner_root(source: DataSource) -> Path | None:
    if source.owner_root is None and multi_user_enabled():
        raise MissingUserError(f"Data source has no owner: {source.id}")
    return source.owner_root


def source_key(source: DataSource) -> str:
    root = _owner_root(source)
    return source.id if root is None else f"{root}|{source.id}"


def source_dir(source: DataSource, name: str, default: Path) -> Path:
    """The owner's folder for `name` ("demo_copies", "logs", ...), or the app's own."""
    root = _owner_root(source)
    return default if root is None else root / name
