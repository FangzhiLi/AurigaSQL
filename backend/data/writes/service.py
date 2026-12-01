"""Preview, apply and discard agent writes; the apply is checked against what the user approved."""

import json
import threading
import time
from dataclasses import dataclass
from typing import Literal

from data.models import DataSource
from data.writes.adapters import RowChange, RowTxn, WriteAdapter, decode_value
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


@dataclass
class RevertPlan:
    id: str
    status: Literal["ok", "cascade", "blocked"]
    target_ids: list[str]
    writes: list[WriteRecord]  # newest first, targets + cascaded
    blocked_rows: list[dict]
    reason: str


def _order(rec: WriteRecord) -> tuple[float, int]:
    """Apply order; applied_at can tie, so the write number breaks ties."""
    return (rec.applied_at or 0.0, int(rec.id[1:]))


def _row_key(row: dict, pk: list[str]) -> tuple:
    return tuple(row[c] for c in pk)


def _effects(rec: WriteRecord) -> list[tuple[tuple, dict | None]]:
    """(key, row state after the write) for every key it touched; keys it vacated come first so a
    primary-key-changing update that moves a row onto another vacated key ends with the row."""
    vacated: list[tuple] = []
    filled: list[tuple[tuple, dict]] = []
    for ch in rec.changes:
        if ch.before is not None:
            key = _row_key(ch.before, rec.pk)
            if ch.after is None or _row_key(ch.after, rec.pk) != key:
                vacated.append(key)
        if ch.after is not None:
            filled.append((_row_key(ch.after, rec.pk), ch.after))
    return [(k, None) for k in vacated] + filled


def _key_id(table: str, key: tuple) -> str:
    return json.dumps([table, list(key)], sort_keys=True)


def _touched(rec: WriteRecord) -> set[str]:
    return {_key_id(rec.table, k) for k, _ in _effects(rec)}


def _expected(writes: list[WriteRecord]) -> dict[str, tuple[str, list[str], tuple, dict | None]]:
    """Per key: the row the newest write in the plan left there (None if it removed the row)."""
    expected: dict[str, tuple[str, list[str], tuple, dict | None]] = {}
    for rec in sorted(writes, key=_order):
        for key, row in _effects(rec):
            expected[_key_id(rec.table, key)] = (rec.table, rec.pk, key, row)
    return expected


def _changed_rows(tx: RowTxn, expected: dict[str, tuple[str, list[str], tuple, dict | None]]) -> list[dict]:
    """Lock the rows and list those that no longer hold what AurigaSQL's last write left there."""
    groups: dict[tuple[str, tuple[str, ...]], list[tuple[tuple, dict | None]]] = {}
    for table, pk, key, row in expected.values():
        groups.setdefault((table, tuple(pk)), []).append((key, row))
    changed = []
    for (table, pk), items in groups.items():
        keys = [tuple(decode_value(v) for v in key) for key, _ in items]
        current = tx.fetch(table, list(pk), keys)
        for (key, want), lookup in zip(items, keys):
            got = current[lookup]
            if got != want:
                changed.append({"table": table, "key": dict(zip(pk, key)), "expected": want, "current": got})
    return changed


def _compensate(tx: RowTxn, rec: WriteRecord) -> None:
    """Undo one applied write: delete what it inserted, re-insert what it deleted, restore updates."""
    remove: list[tuple] = []
    restore: list[dict] = []
    revert: list[dict] = []
    for ch in rec.changes:
        if ch.op == "insert":
            remove.append(_row_key(ch.after, rec.pk))
        elif ch.op == "delete":
            restore.append(ch.before)
        elif _row_key(ch.before, rec.pk) == _row_key(ch.after, rec.pk):
            revert.append(ch.before)
        else:  # the update moved the row to another key
            remove.append(_row_key(ch.after, rec.pk))
            restore.append(ch.before)
    if remove:
        tx.delete(rec.table, rec.pk, [tuple(decode_value(v) for v in k) for k in remove])
    if restore:
        tx.insert(rec.table, restore)
    if revert:
        tx.update(rec.table, rec.pk, revert)


class WriteService:
    def __init__(self, source: DataSource, adapter: WriteAdapter, log: WriteLog):
        self.source = source
        self.adapter = adapter
        self.log = log
        self._lock = source_lock(source.id)
        self._plans: dict[str, RevertPlan] = {}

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

    # ---- revert ----

    def _applied(self, write_id: str) -> WriteRecord:
        rec = self.log.get(write_id)
        if rec.status != "applied":
            raise ValueError(f"Write {write_id} is {rec.status}, not applied.")
        return rec

    def _closure(self, targets: list[WriteRecord]) -> list[WriteRecord]:
        """Targets plus every later applied write that touched their rows (transitively), newest first."""
        chosen = {r.id: r for r in targets}
        start = min(_order(r) for r in targets)
        touched = set().union(*(_touched(r) for r in targets))
        later = [r for r in self.log.applied_after(float("-inf")) if _order(r) > start]
        grew = True
        while grew:
            grew = False
            for rec in later:
                if rec.id not in chosen and _touched(rec) & touched:
                    chosen[rec.id] = rec
                    touched |= _touched(rec)
                    grew = True
        return sorted(chosen.values(), key=_order, reverse=True)

    def plan_revert(self, write_ids: list[str]) -> RevertPlan:
        """Work out what reverting these writes involves; changes no data."""
        if not write_ids:
            raise ValueError("No writes to revert.")
        with self._lock:
            targets = [self._applied(w) for w in dict.fromkeys(write_ids)]
            writes = self._closure(targets)
            with self.adapter.transaction() as tx:
                blocked = _changed_rows(tx, _expected(writes))
            target_ids = [r.id for r in targets]
            if blocked:
                status = "blocked"
                reason = (
                    f"{len(blocked)} row(s) were changed outside AurigaSQL after the write, "
                    "so reverting would overwrite those changes. Nothing was reverted."
                )
            elif len(writes) > len(targets):
                status = "cascade"
                reason = f"{len(writes) - len(targets)} later change(s) touched the same rows and must be reverted too."
            else:
                status, reason = "ok", ""
            plan = RevertPlan(
                id=self.log.next_revert_id(), status=status, target_ids=target_ids,
                writes=writes, blocked_rows=blocked, reason=reason,
            )
            self._plans[plan.id] = plan
            return plan

    def execute_revert(self, plan_id: str) -> list[WriteRecord]:
        """Revert every write in the plan in one transaction, newest first, if the data still matches."""
        with self._lock:
            plan = self._plans[plan_id]
            if plan.status == "blocked":
                raise WriteConflict(plan.reason)
            for rec in plan.writes:
                self._applied(rec.id)
            writes = self._closure([self.log.get(w) for w in plan.target_ids])
            if [r.id for r in writes] != [r.id for r in plan.writes]:
                raise WriteConflict(
                    "Another change touched these rows since the revert was planned, so nothing was reverted. "
                    "Ask for the revert again."
                )
            for table in dict.fromkeys(r.table for r in writes):
                self.adapter.check_table(table)
            with self.adapter.transaction() as tx:
                if _changed_rows(tx, _expected(writes)):
                    raise WriteConflict(
                        "The data changed since the revert was planned, so nothing was reverted. "
                        "Ask for the revert again."
                    )
                for rec in writes:
                    _compensate(tx, rec)
            # Risk: if a log save below fails after the commit, the data is reverted but the log disagrees.
            for rec in writes:
                rec.status = "reverted"
                rec.reverted_by = plan_id
                self.log.update(rec)
            self.log.add_revert(plan_id, [r.id for r in writes], time.time())
            return writes
