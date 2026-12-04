"""Preview, apply and discard agent writes; the apply is checked against what the user approved."""

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Literal

from data.models import DataSource
from data.writes.adapters import RowChange, RowTxn, WriteAdapter, decode_value
from data.writes.guard import WriteRejected, WriteStatement, parse_write_statement
from data.writes.log import WriteLog, WriteRecord

logger = logging.getLogger(__name__)

MAX_WRITE_ROWS = 1000  # default; AURIGASQL_TEST_WRITE_MAX_ROWS overrides it


def max_write_rows() -> int:
    """The most rows one write may change: AURIGASQL_TEST_WRITE_MAX_ROWS when a positive integer."""
    try:
        value = int(os.environ.get("AURIGASQL_TEST_WRITE_MAX_ROWS", ""))
    except ValueError:
        return MAX_WRITE_ROWS
    return value if value > 0 else MAX_WRITE_ROWS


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


def _befores(rec: WriteRecord) -> dict[str, tuple[tuple, dict | None]]:
    """Per key the write touched: the row it found there (None where it inserted onto an empty key)."""
    found: dict[str, tuple[tuple, dict | None]] = {}
    for ch in rec.changes:
        if ch.before is not None:
            key = _row_key(ch.before, rec.pk)
            found[_key_id(rec.table, key)] = (key, ch.before)
    for ch in rec.changes:
        if ch.after is not None:
            key = _row_key(ch.after, rec.pk)
            found.setdefault(_key_id(rec.table, key), (key, None))
    return found


_Expected = dict[str, tuple[str, list[str], tuple, dict | None]]


def _walk(writes: list[WriteRecord]) -> tuple[_Expected, dict[str, dict]]:
    """Replay the writes oldest first, per key.

    Returns the row the newest write left at each key (None if it removed the row) and the keys where a
    later write found something other than what the previous write left: changed outside AurigaSQL.
    """
    expected: _Expected = {}
    gaps: dict[str, dict] = {}
    for rec in sorted(writes, key=_order):
        for kid, (key, found) in _befores(rec).items():
            if kid in expected and expected[kid][3] != found and kid not in gaps:
                # "current" here is the row the later write found, not the live row.
                gaps[kid] = {
                    "table": rec.table, "key": dict(zip(rec.pk, key)), "expected": expected[kid][3], "current": found,
                    "found_by_write": rec.id,
                }
        for key, row in _effects(rec):
            expected[_key_id(rec.table, key)] = (rec.table, rec.pk, key, row)
    return expected, gaps


def _restored(writes: list[WriteRecord]) -> _Expected:
    """Per key: the row there before the oldest of these writes touched it (None where there was none),
    i.e. what reverting all of them leaves."""
    out: _Expected = {}
    for rec in sorted(writes, key=_order):
        for kid, (key, found) in _befores(rec).items():
            out.setdefault(kid, (rec.table, rec.pk, key, found))
    return out


def _live_differences(tx: RowTxn, expected: _Expected) -> dict[str, dict]:
    """Lock the rows and return those whose live state is not the expected one, by key id."""
    groups: dict[tuple[str, tuple[str, ...]], list[tuple[str, tuple, dict | None]]] = {}
    for kid, (table, pk, key, row) in expected.items():
        groups.setdefault((table, tuple(pk)), []).append((kid, key, row))
    out: dict[str, dict] = {}
    for (table, pk), items in groups.items():
        keys = [tuple(decode_value(v) for v in key) for _, key, _ in items]
        current = tx.fetch(table, list(pk), keys)
        for (kid, key, want), lookup in zip(items, keys):
            got = current[lookup]
            if got != want:
                out[kid] = {
                    "table": table, "key": dict(zip(pk, key)), "expected": want, "current": got, "found_by_write": None,
                }
    return out


def _changed_rows(tx: RowTxn, writes: list[WriteRecord]) -> list[dict]:
    """Lock the rows and list those changed outside AurigaSQL, between the writes or since the newest."""
    expected, changed = _walk(writes)
    for kid, row in _live_differences(tx, expected).items():
        changed.setdefault(kid, row)
    return list(changed.values())


def _expect_count(done: int, wanted: int, what: str, table: str) -> None:
    if done != wanted:
        raise WriteConflict(
            f"Reverting would {what} {wanted} row(s) in {table} but matched {done}, so nothing was reverted."
        )


def _compensate(tx: RowTxn, rec: WriteRecord) -> None:
    """Undo one applied write: delete what it inserted, re-insert what it deleted, restore updates.
    Every row must be where the write left it; otherwise this raises and the transaction rolls back."""
    remove: list[tuple] = []
    restore: list[dict] = []
    revert: list[dict] = []
    for ch in rec.changes:
        if ch.op == "insert":
            remove.append(_row_key(ch.after, rec.pk))
        elif ch.op == "delete":
            restore.append(ch.before)
        elif ch.before == ch.after:
            continue  # the update changed nothing in this row
        elif _row_key(ch.before, rec.pk) == _row_key(ch.after, rec.pk):
            revert.append(ch.before)
        else:  # the update moved the row to another key
            remove.append(_row_key(ch.after, rec.pk))
            restore.append(ch.before)
    if remove:
        keys = [tuple(decode_value(v) for v in k) for k in remove]
        _expect_count(tx.delete(rec.table, rec.pk, keys), len(remove), "delete", rec.table)
    if restore:
        _expect_count(tx.insert(rec.table, restore), len(restore), "re-insert", rec.table)
    if revert:
        _expect_count(tx.update(rec.table, rec.pk, revert), len(revert), "restore", rec.table)


class WriteService:
    def __init__(self, source: DataSource, adapter: WriteAdapter, log: WriteLog):
        self.source = source
        self.adapter = adapter
        self.log = log
        self._lock = source_lock(source.id)
        self._plans: dict[str, RevertPlan] = {}
        # Callers such as open_demo_copy build the service while holding the source lock (it is not
        # reentrant), so only try it: every apply and revert settles first anyway.
        if self._lock.acquire(blocking=False):
            try:
                self._recover()
            finally:
                self._lock.release()

    # ---- writes a crash left half-way ----
    #
    # apply and execute_revert save the record as applying / reverting, with what they are about to commit,
    # before the database commit, and as applied / reverted after it. A record still applying or reverting
    # therefore names a commit that may or may not have happened; the data says which.

    def _recover(self) -> None:
        """Settle every applying / reverting record. Call with the source lock held; never raises."""
        unsettled = self.log.unsettled()
        for rec in [r for r in unsettled if r.status == "applying"]:
            self._settle_apply(rec)
        groups: dict[str | None, list[WriteRecord]] = {}
        for rec in unsettled:
            if rec.status == "reverting":
                groups.setdefault(rec.reverted_by, []).append(rec)
        for plan_id, writes in groups.items():
            self._settle_revert(plan_id, writes)

    def _settle_apply(self, rec: WriteRecord) -> None:
        """applying -> applied if the data shows the write, discarded if it shows the rows untouched.
        If it shows neither (changed outside since), applied: a revert then shows the difference
        instead of the change being lost from the log."""
        try:
            with self.adapter.transaction() as tx:
                committed = not _live_differences(tx, _walk([rec])[0])
                untouched = not committed and not _live_differences(tx, _restored([rec]))
            if untouched:
                rec.status, rec.changes, rec.applied_at = "discarded", [], None
            else:
                if not committed:
                    logger.warning("Write %s: rows match neither side of the write; keeping it as applied.", rec.id)
                rec.status = "applied"
            self.log.update(rec)
        except Exception:
            logger.exception("Could not settle write %s; it stays %s until the next try.", rec.id, rec.status)

    def _settle_revert(self, plan_id: str | None, writes: list[WriteRecord]) -> None:
        """reverting -> reverted if the data shows the rows restored, else back to applied (as in
        _settle_apply, a revert of the applied write then shows any difference)."""
        try:
            with self.adapter.transaction() as tx:
                reverted = not _live_differences(tx, _restored(writes))
                if not reverted and _live_differences(tx, _walk(writes)[0]):
                    logger.warning("Revert %s: rows match neither side; keeping its writes as applied.", plan_id)
            for rec in writes:
                rec.status = "reverted" if reverted else "applied"
                if not reverted:
                    rec.reverted_by = None
            entry = {"id": plan_id, "write_ids": [r.id for r in writes], "at": time.time()} if reverted else None
            self.log.update_many(writes, revert=entry)
        except Exception:
            logger.exception("Could not settle revert %s; its writes stay reverting until the next try.", plan_id)

    def preview(self, *, task_id: str, turn: int, sql: str, thread_label: str = "") -> WriteRecord:
        stmt = parse_write_statement(sql, self.source.engine)
        pk = self.adapter.primary_key(stmt.table)
        if not pk:
            raise WriteRejected(f"Table {stmt.table} has no primary key, so its changes cannot be previewed or reverted.", "unsafe_table")
        changes = self.adapter.run_captured(stmt, commit=False)
        if not changes:
            raise WriteRejected("The statement would not change any rows.", "no_rows")
        if stmt.kind == "update" and all(c.before == c.after for c in changes):
            raise WriteRejected("This change would not modify any rows.", "already_matches")
        limit = max_write_rows()
        if len(changes) > limit:
            raise WriteRejected(
                f"The statement would change {len(changes)} rows; the limit is {limit}. Narrow it with a WHERE clause.",
                "too_many_rows", rows=len(changes), limit=limit,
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
            self._recover()
            rec = self._pending(write_id)
            stmt = parse_write_statement(rec.sql, self.source.engine)

            def verify(actual: list[RowChange]) -> None:
                if not same_effect(stmt, rec.preview, actual, rec.pk):
                    raise WriteConflict(
                        "The data changed since the preview, so the write was not applied. "
                        "Ask for the change again and confirm the new preview."
                    )
                # Still inside the transaction: record what is about to be committed. If this save fails,
                # the adapter rolls back; if the process dies after the commit, a restart finds it applying.
                rec.changes, rec.status, rec.applied_at = actual, "applying", time.time()
                self.log.update(rec)

            try:
                self.adapter.run_captured(stmt, commit=True, verify=verify)
            except BaseException:
                if rec.status == "applying":
                    # Failed at or after the commit (or saving the intent): the data says what happened.
                    self._settle_apply(rec)
                else:
                    # The adapter rolled back; a failed apply must never stay pending.
                    rec.status = "discarded"
                    self.log.update(rec)
                raise
            rec.status = "applied"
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
        if rec.status == "reset":
            raise ValueError(f"Write {write_id} cannot be reverted: the database was reset to the original.")
        if rec.status != "applied":
            raise ValueError(f"Write {write_id} is {rec.status}, not applied.")
        return rec

    def _closure(self, targets: list[WriteRecord]) -> list[WriteRecord]:
        """Targets plus every applied write that later changed a row of a write already chosen
        (transitively), newest first."""
        chosen = {r.id: (_order(r), _touched(r), r) for r in targets}
        start = min(order for order, _, _ in chosen.values())
        later = [
            (_order(r), _touched(r), r) for r in self.log.applied_after(float("-inf")) if _order(r) > start
        ]
        grew = True
        while grew:
            grew = False
            for order, keys, rec in later:
                if rec.id not in chosen and any(
                    order > m_order and keys & m_keys for m_order, m_keys, _ in list(chosen.values())
                ):
                    chosen[rec.id] = (order, keys, rec)
                    grew = True
        return sorted((r for _, _, r in chosen.values()), key=_order, reverse=True)

    def plan_revert(self, write_ids: list[str]) -> RevertPlan:
        """Work out what reverting these writes involves; changes no data."""
        if not write_ids:
            raise ValueError("No writes to revert.")
        with self._lock:
            self._recover()
            targets = [self._applied(w) for w in dict.fromkeys(write_ids)]
            writes = self._closure(targets)
            with self.adapter.transaction() as tx:
                blocked = _changed_rows(tx, writes)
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

    def get_plan(self, plan_id: str) -> RevertPlan:
        """A plan that has been made and neither executed nor forgotten (KeyError otherwise)."""
        return self._plans[plan_id]

    def forget_plan(self, plan_id: str) -> None:
        self._plans.pop(plan_id, None)

    def execute_revert(self, plan_id: str) -> list[WriteRecord]:
        """Revert every write in the plan in one transaction, newest first, if the data still matches."""
        with self._lock:
            self._recover()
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
            try:
                with self.adapter.transaction() as tx:
                    if _changed_rows(tx, writes):
                        raise WriteConflict(
                            "The data changed since the revert was planned, so nothing was reverted. "
                            "Ask for the revert again."
                        )
                    for rec in writes:
                        _compensate(tx, rec)
                    # Still inside the transaction: if this save fails, nothing is reverted.
                    for rec in writes:
                        rec.status, rec.reverted_by = "reverting", plan_id
                    try:
                        self.log.update_many(writes)
                    except BaseException:
                        for rec in writes:
                            rec.status, rec.reverted_by = "applied", None
                        raise
            except BaseException:
                if writes[0].status == "reverting":
                    # Failed at or after the commit: the data says whether the revert happened.
                    self._settle_revert(plan_id, writes)
                raise
            for rec in writes:
                rec.status = "reverted"
            self.log.update_many(writes, revert={"id": plan_id, "write_ids": [r.id for r in writes], "at": time.time()})
            return writes
