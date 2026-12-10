"""Per-user writable copies of the bundled demo SQLite databases.

The bundled original is only ever read (file copy / hashing); all writes go to
the copy under ``<runtime root>/demo_copies``. Do not import ``data.writes``
here: ``data.writes.adapters`` imports this module.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from shared.config import RUNTIME_ROOT

from .models import DataSource
from .scope import source_dir, source_key

BASE_DIR: Path | None = None

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


@dataclass(frozen=True)
class CopyState:
    path: Path
    created: bool
    recreated: bool
    original_changed: bool


def demo_writes_enabled() -> bool:
    return os.environ.get("AURIGASQL_DEMO_WRITES", "").strip().lower() != "false"


def is_demo_writable(source: DataSource) -> bool:
    return (
        demo_writes_enabled()
        and source.source_type == "demo"
        and source.engine == "sqlite"
        and bool(source.ready)
        and bool(source.db_path)
    )


def _safe(source_id: str) -> str:
    # Same rule as data/writes/log.py::_safe (replicated to avoid an import cycle).
    return re.sub(r"[^A-Za-z0-9._-]", "_", source_id)


def _base(source: DataSource) -> Path:
    default = Path(BASE_DIR) if BASE_DIR is not None else RUNTIME_ROOT / "demo_copies"
    return source_dir(source, "demo_copies", default)


def copy_path(source: DataSource) -> Path:
    return _base(source) / f"{_safe(source.id)}.sqlite"


def _fingerprint_path(source: DataSource) -> Path:
    return copy_path(source).with_suffix(".json")


def _lock_for(source: DataSource) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(source_key(source), threading.Lock())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _replace(src: Path, dst: Path) -> None:
    attempts = 5 if sys.platform == "win32" else 1
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.2)


def _atomic_write(target: Path, writer) -> None:
    tmp = target.with_name(f"{target.name}.tmp-{uuid.uuid4().hex}")
    try:
        writer(tmp)
        _replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def _write_copy(source: DataSource) -> Path:
    original = Path(source.db_path)
    target = copy_path(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    stat = original.stat()
    fingerprint = {
        "original": str(original),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "sha256": _sha256(original),
        "created_at": time.time(),
    }
    _atomic_write(target, lambda tmp: shutil.copyfile(original, tmp))
    _atomic_write(
        _fingerprint_path(source),
        lambda tmp: tmp.write_text(json.dumps(fingerprint), encoding="utf-8"),
    )
    return target


def _read_fingerprint(source: DataSource) -> dict | None:
    try:
        data = json.loads(_fingerprint_path(source).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _original_changed(source: DataSource, recorded: dict) -> bool:
    """Caller holds the per-source copy lock. Refreshes size/mtime when only those changed."""
    stat = Path(source.db_path).stat()
    if stat.st_size == recorded.get("size") and stat.st_mtime_ns == recorded.get("mtime_ns"):
        return False
    if _sha256(Path(source.db_path)) != recorded.get("sha256"):
        return True
    refreshed = dict(recorded, size=stat.st_size, mtime_ns=stat.st_mtime_ns)
    try:
        _atomic_write(
            _fingerprint_path(source),
            lambda tmp: tmp.write_text(json.dumps(refreshed), encoding="utf-8"),
        )
    except OSError:
        pass  # best effort; the next check just hashes again
    return False


def _has_copy(source: DataSource) -> bool:
    try:
        return copy_path(source).stat().st_size > 0  # a 0-byte file is a stray empty DB, not a copy
    except OSError:
        return False


def original_changed(source: DataSource) -> bool:
    """Whether the bundled original differs from what the copy was made from. Never creates a copy."""
    with _lock_for(source):
        if not _has_copy(source):
            return False
        recorded = _read_fingerprint(source)
        return recorded is not None and _original_changed(source, recorded)


def ensure_copy(source: DataSource) -> CopyState:
    """Return the copy, creating it on first use. Never overwrites an existing copy."""
    path = copy_path(source)
    with _lock_for(source):
        recorded = _read_fingerprint(source)
        if _has_copy(source):
            changed = recorded is not None and _original_changed(source, recorded)
            return CopyState(path, created=False, recreated=False, original_changed=changed)
        _write_copy(source)
        return CopyState(path, created=recorded is None, recreated=recorded is not None, original_changed=False)


def overwrite_copy(source: DataSource) -> Path:
    """Replace the copy with a fresh copy of the original and record its fingerprint."""
    with _lock_for(source):
        return _write_copy(source)
