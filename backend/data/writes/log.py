"""Persisted per-data-source log of agent writes (pending / applied / discarded / reverted).

applying and reverting are written just before the database commit: a record left in one of them
(the process died, or the save after the commit failed) is settled by WriteService against the data."""

import json
import os
import re
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from data.writes.adapters import RowChange
from shared.config import RUNTIME_ROOT

WriteStatus = Literal["pending", "applying", "applied", "discarded", "reverting", "reverted", "reset"]
UNSETTLED: tuple[str, ...] = ("applying", "reverting")


class WriteLogCorrupt(RuntimeError):
    pass


@dataclass
class WriteRecord:
    id: str
    source_id: str
    task_id: str
    turn: int
    table: str
    kind: str
    sql: str
    pk: list[str]
    preview: list[RowChange]
    changes: list[RowChange]
    status: WriteStatus
    created_at: float
    applied_at: float | None = None
    reverted_by: str | None = None
    thread_label: str = ""


def _record_from_dict(d: dict) -> WriteRecord:
    d = dict(d)
    d["preview"] = [RowChange(**c) for c in d.get("preview", [])]
    d["changes"] = [RowChange(**c) for c in d.get("changes", [])]
    return WriteRecord(**d)


def _fsync_dir(path: Path) -> None:
    """Make a rename in this directory durable (POSIX; Windows cannot open a directory for this)."""
    if os.name != "posix":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class WriteLog:
    def __init__(self, path: Path):
        self._path = Path(path)
        self._lock = threading.Lock()
        self._records: dict[str, WriteRecord] = {}
        self._reverts: list[dict] = []
        self._next_write = 1
        self._next_revert = 1
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            self._next_write = int(data["next_write"])
            self._next_revert = int(data["next_revert"])
            self._reverts = list(data["reverts"])
            self._records = {r["id"]: _record_from_dict(r) for r in data["records"]}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise WriteLogCorrupt(f"Write log {self._path} is unreadable ({exc}); not resetting it.") from exc
        # A log is loaded once per process, so nothing can still be waiting on a pending write
        # (e.g. one left by a backend restart): it can never be applied.
        stale = [r for r in self._records.values() if r.status == "pending"]
        for rec in stale:
            rec.status = "discarded"
        if stale:
            self._save()

    def _save(self) -> None:
        data = {
            "next_write": self._next_write,
            "next_revert": self._next_revert,
            "reverts": self._reverts,
            "records": [asdict(r) for r in self._records.values()],
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        # On disk before the rename, and the rename itself on disk before returning: apply and revert save
        # their intent just before a database commit, so a save must survive a power loss, not only a crash.
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(data))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self._path)
        _fsync_dir(self._path.parent)

    def next_write_id(self) -> str:
        with self._lock:
            wid = f"W{self._next_write}"
            self._next_write += 1
            self._save()
            return wid

    def next_revert_id(self) -> str:
        with self._lock:
            rid = f"R{self._next_revert}"
            self._next_revert += 1
            self._save()
            return rid

    def add(self, rec: WriteRecord) -> None:
        with self._lock:
            self._records[rec.id] = rec
            self._save()

    def update(self, rec: WriteRecord) -> None:
        with self._lock:
            if rec.id not in self._records:
                raise KeyError(rec.id)
            self._records[rec.id] = rec
            self._save()

    def update_many(self, recs: list[WriteRecord], revert: dict | None = None) -> None:
        """Store several records, and optionally a revert entry, with one save."""
        with self._lock:
            for rec in recs:
                if rec.id not in self._records:
                    raise KeyError(rec.id)
            for rec in recs:
                self._records[rec.id] = rec
            if revert is not None:
                self._reverts.append(dict(revert))
            self._save()

    def unsettled(self) -> list[WriteRecord]:
        """Records whose commit may or may not have happened (applying / reverting), in write order."""
        with self._lock:
            hits = [r for r in self._records.values() if r.status in UNSETTLED]
        return sorted(hits, key=lambda r: int(r.id[1:]))

    def get(self, write_id: str) -> WriteRecord:
        with self._lock:
            return self._records[write_id]

    def for_task(self, task_id: str) -> list[WriteRecord]:
        with self._lock:
            return [r for r in self._records.values() if r.task_id == task_id]

    def applied_after(self, applied_at: float) -> list[WriteRecord]:
        with self._lock:
            hits = [
                r for r in self._records.values()
                if r.status == "applied" and r.applied_at is not None and r.applied_at > applied_at
            ]
        return sorted(hits, key=lambda r: r.applied_at)

    def add_revert(self, revert_id: str, write_ids: list[str], at: float) -> None:
        with self._lock:
            self._reverts.append({"id": revert_id, "write_ids": list(write_ids), "at": at})
            self._save()

    def mark_reset(self) -> list[str]:
        """Mark every applied (or unsettled) write as reset (its data is gone); returns their ids in write order."""
        with self._lock:
            hits = [r for r in self._records.values() if r.status == "applied" or r.status in UNSETTLED]
            for rec in hits:
                rec.status = "reset"
            if hits:
                self._save()
        return [r.id for r in sorted(hits, key=lambda r: int(r.id[1:]))]

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for r in self._records.values() if r.status == "applied")

    def reverts(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._reverts]


_logs: dict[Path, WriteLog] = {}
_logs_lock = threading.Lock()


def _safe(source_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", source_id)


def write_log_for(source_id: str, base_dir: Path | None = None) -> WriteLog:
    path = Path(base_dir or RUNTIME_ROOT) / "write_logs" / f"{_safe(source_id)}.json"
    with _logs_lock:
        if path not in _logs:
            _logs[path] = WriteLog(path)
        return _logs[path]
