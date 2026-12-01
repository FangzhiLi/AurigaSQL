"""Preview, apply and discard agent writes; the apply is checked against what the user approved."""

import json
import threading
import time

from data.models import DataSource
from data.writes.adapters import RowChange, WriteAdapter
from data.writes.guard import WriteRejected, WriteStatement, parse_write_statement
from data.writes.log import WriteLog, WriteRecord

MAX_WRITE_ROWS = 1000


class WriteConflict(Exception):
    """The applied effect differs from the previewed one; the user must confirm again."""


def _pk_key(change: RowChange, pk: list[str]) -> str:
    row = change.before if change.before is not None else change.after
    return json.dumps([(row or {}).get(c) for c in pk])


def same_effect(
    stmt: WriteStatement, preview: list[RowChange], actual: list[RowChange], pk: list[str]
) -> bool:
    """Would applying give the user what the preview showed?

    INSERT: the VALUES are fixed by the SQL text, so only the row count is compared (defaults and
    volatile functions may differ). UPDATE/DELETE: the same rows (by primary key) must be in the same
    state before the write; the SQL then has the approved effect, and volatile SET values may differ.
    """
    if len(preview) != len(actual):
        return False
    if stmt.kind == "insert":
        return True
    expected = {_pk_key(c, pk): c.before for c in preview}
    found = {_pk_key(c, pk): c.before for c in actual}
    return len(expected) == len(preview) and expected == found


_source_locks: dict[str, threading.Lock] = {}
_source_locks_guard = threading.Lock()


def source_lock(source_id: str) -> threading.Lock:
    """One lock per data source, shared by every WriteService (and revert) instance for it."""
    with _source_locks_guard:
        return _source_locks.setdefault(source_id, threading.Lock())


class WriteService:
    def __init__(self, source: DataSource, adapter: WriteAdapter, log: WriteLog):
        self.source = source
        self.adapter = adapter
        self.log = log
        self._lock = source_lock(source.id)

    def preview(self, *, task_id: str, turn: int, sql: str, thread_label: str = "") -> WriteRecord:
        stmt = parse_write_statement(sql, self.source.engine)
        pk = self.adapter.primary_key(stmt.table)
        if not pk:
            raise WriteRejected(f"Table {stmt.table} has no primary key, so its changes cannot be previewed or reverted.")
        changes = self.adapter.run_captured(stmt, commit=False)
        if not changes:
            raise WriteRejected("The statement would not change any rows.")
        if len(changes) > MAX_WRITE_ROWS:
            raise WriteRejected(
                f"The statement would change {len(changes)} rows; the limit is {MAX_WRITE_ROWS}. Narrow it with a WHERE clause."
            )
        rec = WriteRecord(
            id=self.log.next_write_id(), source_id=self.source.id, task_id=task_id, turn=turn,
            table=stmt.table, kind=stmt.kind, sql=sql, pk=pk, preview=changes, changes=[],
            status="pending", created_at=time.time(), thread_label=thread_label,
        )
        self.log.add(rec)
        return rec

    def _pending(self, write_id: str) -> WriteRecord:
        rec = self.log.get(write_id)
        if rec.status != "pending":
            raise ValueError(f"Write {write_id} is {rec.status}, not pending.")
        return rec

    def apply(self, write_id: str) -> WriteRecord:
        with self._lock:
            rec = self._pending(write_id)
            stmt = parse_write_statement(rec.sql, self.source.engine)

            def verify(actual: list[RowChange]) -> None:
                if not same_effect(stmt, rec.preview, actual, rec.pk):
                    raise WriteConflict(
                        "The data changed since the preview, so the write was not applied. "
                        "Ask for the change again and confirm the new preview."
                    )

            try:
                changes = self.adapter.run_captured(stmt, commit=True, verify=verify)
            except BaseException:
                # The adapter rolled back; a failed apply must never stay pending.
                rec.status = "discarded"
                self.log.update(rec)
                raise
            # Risk: if the log save below fails after the commit, the data changed but the record is not applied.
            rec.changes = changes
            rec.status = "applied"
            rec.applied_at = time.time()
            self.log.update(rec)
            return rec

    def discard(self, write_id: str) -> WriteRecord:
        with self._lock:
            rec = self._pending(write_id)
            rec.status = "discarded"
            self.log.update(rec)
            return rec
