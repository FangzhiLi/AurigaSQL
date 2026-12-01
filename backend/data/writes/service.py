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


def _canon(row: dict | None, cols: list[str] | None = None) -> str:
    row = row or {}
    if cols is not None:
        lowered = {k.lower(): v for k, v in row.items()}
        row = {c.lower(): lowered.get(c.lower()) for c in cols}
    return json.dumps(row, sort_keys=True)


def _pk_key(change: RowChange, pk: list[str]) -> str:
    row = change.before if change.before is not None else change.after
    return json.dumps([(row or {}).get(c) for c in pk])


def same_effect(
    stmt: WriteStatement, preview: list[RowChange], actual: list[RowChange], pk: list[str]
) -> bool:
    if len(preview) != len(actual):
        return False
    if stmt.kind == "insert":
        if stmt.set_columns:
            cols = list(stmt.set_columns)
        else:
            sample = next((c.after for c in preview if c.after), {})
            pkset = {c.lower() for c in pk}
            cols = [c for c in sample if c.lower() not in pkset]
        return sorted(_canon(c.after, cols) for c in preview) == sorted(_canon(c.after, cols) for c in actual)

    by_pk = {_pk_key(c, pk): c for c in preview}
    actual_by_pk = {_pk_key(c, pk): c for c in actual}
    if len(by_pk) != len(preview) or by_pk.keys() != actual_by_pk.keys():
        return False
    if stmt.kind == "update":
        cols = list(stmt.set_columns)
        return all(_canon(by_pk[k].after, cols) == _canon(actual_by_pk[k].after, cols) for k in by_pk)
    return True


class WriteService:
    def __init__(self, source: DataSource, adapter: WriteAdapter, log: WriteLog):
        self.source = source
        self.adapter = adapter
        self.log = log
        self._lock = threading.Lock()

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
            except WriteConflict:
                rec.status = "discarded"
                self.log.update(rec)
                raise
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
