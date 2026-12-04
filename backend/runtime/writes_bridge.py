"""Connects the agent's write_data / revert_data tool calls to the user's confirmation.

The agent asks over IPC; the runtime previews (or plans the revert), publishes a confirmation
event and waits for ``/confirm_write`` or ``/confirm_revert``. Only those endpoints can approve,
and each answer is accepted once, for the exact write or revert id the session is waiting on.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from data.models import DataSource
from data.writes.adapters import RowChange
from data.writes.guard import WriteRejected
from data.writes.log import WriteRecord
from data.writes.registry import service_for
from data.writes.service import RevertPlan, WriteConflict, WriteService

if TYPE_CHECKING:
    from runtime.runtime import DbAgentRuntime, SessionState

logger = logging.getLogger(__name__)

CONFIRM_TIMEOUT_SECS = 600
ANOTHER_PENDING = "Another change is waiting for confirmation."
REVERT_NOTE = "[system] Write {id} was reverted by the user; the rows are back to their previous values."
_POLL_SECS = 0.25
_THREAD_LABEL_CHARS = 80


def _rows(changes: list[RowChange]) -> list[dict[str, Any]]:
    return [{"before": c.before, "after": c.after} for c in changes]


# applying / reverting last only while the source lock is held (or until a restart settles them):
# the client sees the status the write had before.
_CLIENT_STATUS = {"applying": "pending", "reverting": "applied"}


def write_summary(rec: WriteRecord) -> dict[str, Any]:
    """A write as the client sees it: applied rows once applied, otherwise the preview."""
    status = _CLIENT_STATUS.get(rec.status, rec.status)
    rows = rec.changes if status in ("applied", "reverted") else rec.preview
    return {
        "write_id": rec.id, "source_id": rec.source_id, "task_id": rec.task_id, "turn": rec.turn,
        "table": rec.table, "kind": rec.kind, "pk": list(rec.pk), "sql": rec.sql, "row_count": len(rows),
        "rows": _rows(rows),
        "status": status, "created_at": rec.created_at, "applied_at": rec.applied_at,
        "reverted_by": rec.reverted_by, "thread_label": rec.thread_label,
    }


def _plan_writes(plan: RevertPlan) -> list[dict[str, Any]]:
    return [
        {"write_id": r.id, "task_id": r.task_id, "thread_label": r.thread_label, "table": r.table,
         "kind": r.kind, "pk": list(r.pk), "rows": _rows(r.changes)}
        for r in plan.writes
    ]


def plan_payload(plan: RevertPlan, source_id: str) -> dict[str, Any]:
    """A revert plan as JSON. A blocked row with ``found_by_write`` set shows, as "current", the row
    that later AurigaSQL write found (an edit made between two writes), not the live row."""
    return {
        "revert_id": plan.id, "source_id": source_id, "status": plan.status, "target_ids": plan.target_ids,
        "reason": plan.reason, "writes": _plan_writes(plan), "blocked_rows": plan.blocked_rows,
        "sql": [r.sql for r in plan.writes],
    }


# What the turn ends with when the user declines; the agent is not asked to say it.
WRITE_DECLINED_TEXT = "The change was not applied."
REVERT_DECLINED_TEXT = "Nothing was reverted."


def _not_applied(reason: str) -> str:
    return f"Not applied ({reason}). Do not retry unless the user asks."


@dataclass
class _Wait:
    task_id: str
    decision: asyncio.Future[str]
    outcome: asyncio.Future[dict[str, Any]]


class WriteBridge:
    def __init__(self, runtime: DbAgentRuntime) -> None:
        self._rt = runtime
        self._write_waits: dict[tuple[str, str], _Wait] = {}  # (source id, write id)
        self._revert_waits: dict[tuple[str, str], _Wait] = {}  # (source id, revert id)
        self._busy: set[str] = set()  # sessions with a write or revert being previewed or confirmed
        self._reverting: set[tuple[str, str]] = set()

    # ---- agent side (IPC) ----

    async def handle_write(
        self, state: SessionState, sql: str, req_path: Optional[Path], stop: Optional[asyncio.Event]
    ) -> str:
        if not state.data_session.writable:
            return "Writes are not available in this session."
        if state.task_id in self._busy:
            return ANOTHER_PENDING
        if state.cancelled:
            return _not_applied("cancelled")
        self._busy.add(state.task_id)
        try:
            return await self._write(state, sql, req_path, stop)
        finally:
            self._busy.discard(state.task_id)

    async def _write(
        self, state: SessionState, sql: str, req_path: Optional[Path], stop: Optional[asyncio.Event]
    ) -> str:
        source = state.data_session.source
        try:
            service = service_for(source)
            rec = await asyncio.to_thread(
                service.preview, task_id=state.task_id, turn=state.turn, sql=sql,
                thread_label=state.user_query[:_THREAD_LABEL_CHARS],
            )
        except WriteRejected as exc:
            self._rt._publish_event(state, {
                "type": "write_rejected", "turn": state.turn, "category": exc.category,
                "rows": exc.rows, "limit": exc.limit,
            })
            return str(exc)
        except Exception as exc:
            return f"Could not preview the statement: {exc}"
        loop = asyncio.get_running_loop()
        wait = _Wait(state.task_id, loop.create_future(), loop.create_future())
        if state.cancelled or (stop is not None and stop.is_set()):
            wait.decision.set_result("cancelled")
        else:
            self._write_waits[(source.id, rec.id)] = wait
            state.pending_write_id = rec.id
            self._rt._publish_event(state, {
                "type": "write_confirmation_request", "write_id": rec.id, "turn": rec.turn, "table": rec.table,
                "kind": rec.kind, "pk": list(rec.pk), "row_count": len(rec.preview), "rows": _rows(rec.preview),
            })
            self._rt._publish_event(state, {"type": "runtime_status", "status": "waiting_user"})
        try:
            decision = await self._await_decision(wait, req_path)
            return await self._settle_write(state, service, rec, wait, decision)
        finally:
            self._write_waits.pop((source.id, rec.id), None)
            state.pending_write_id = None
            if not wait.outcome.done():
                wait.outcome.set_result({"status": "discarded", "reason": "cancelled"})
            if not state.cancelled:
                self._rt._publish_event(state, {"type": "runtime_status", "status": "running"})

    async def _settle_write(
        self, state: SessionState, service: WriteService, rec: WriteRecord, wait: _Wait, decision: str
    ) -> str:
        if decision == "apply":
            try:
                applied = await asyncio.to_thread(service.apply, rec.id)
            except Exception as exc:  # the service discarded the record and rolled back
                if not isinstance(exc, WriteConflict):
                    logger.warning("write apply failed task_id=%s write_id=%s: %s", state.task_id, rec.id, exc)
                self._rt._publish_event(state, {"type": "write_discarded", "write_id": rec.id, "reason": "conflict"})
                wait.outcome.set_result({"status": "conflict", "message": str(exc)})
                return _not_applied("conflict" if isinstance(exc, WriteConflict) else f"error: {exc}")
            self._rt._publish_event(state, {
                "type": "write_applied", "write_id": applied.id, "turn": applied.turn, "table": applied.table,
                "kind": applied.kind, "row_count": len(applied.changes),
            })
            wait.outcome.set_result({"status": "applied", "write": write_summary(applied)})
            # The client shows the changed rows from the write itself, so the agent is not asked for a
            # SELECT (deleted rows are gone, and repeating the write's WHERE often matches nothing once
            # the rows are fixed). It may still make another write the request needs.
            verb = {"insert": "added", "update": "updated", "delete": "deleted"}.get(applied.kind, "changed")
            return (
                f"Applied {applied.kind} on {applied.table}: {len(applied.changes)} row(s) {verb} (write {applied.id}). "
                "The app shows the changed rows, so don't SELECT them. "
                "If the request needs another write, propose it now; otherwise finish with one short sentence."
            )
        reason = "declined" if decision == "discard" else decision
        try:
            rec = await asyncio.to_thread(service.discard, rec.id)
        except Exception:
            logger.exception("write discard failed task_id=%s write_id=%s", state.task_id, rec.id)
        self._rt._publish_event(state, {"type": "write_discarded", "write_id": rec.id, "reason": reason})
        wait.outcome.set_result({"status": "discarded", "reason": reason, "write": write_summary(rec)})
        if reason == "declined":
            state.closing_text = WRITE_DECLINED_TEXT
        return _not_applied(reason)

    async def handle_revert(
        self, state: SessionState, write_id: str, req_path: Optional[Path], stop: Optional[asyncio.Event]
    ) -> str:
        if not state.data_session.writable:
            return "Reverts are not available in this session."
        if state.task_id in self._busy:
            return ANOTHER_PENDING
        if state.cancelled:
            return "Not reverted (cancelled)."
        self._busy.add(state.task_id)
        try:
            return await self._revert(state, write_id, req_path, stop)
        finally:
            self._busy.discard(state.task_id)

    async def _revert(
        self, state: SessionState, write_id: str, req_path: Optional[Path], stop: Optional[asyncio.Event]
    ) -> str:
        source = state.data_session.source
        service = service_for(source)
        try:
            plan = await asyncio.to_thread(service.plan_revert, [write_id])
        except KeyError:
            return f"Not reverted (unknown write {write_id})."
        except Exception as exc:
            return f"Not reverted ({exc})."
        if plan.status == "blocked":
            service.forget_plan(plan.id)
            self._rt._publish_event(state, {
                "type": "revert_blocked", "write_ids": plan.target_ids, "reason": plan.reason,
                "rows": plan.blocked_rows, "sql": [r.sql for r in plan.writes],
            })
            return f"Not reverted (blocked). {plan.reason}"
        if state.cancelled or (stop is not None and stop.is_set()):
            service.forget_plan(plan.id)
            return "Not reverted (cancelled)."
        loop = asyncio.get_running_loop()
        wait = _Wait(state.task_id, loop.create_future(), loop.create_future())
        key = (source.id, plan.id)
        self._revert_waits[key] = wait
        state.pending_revert_id = plan.id
        self._rt._publish_event(state, {
            "type": "revert_confirmation_request", "revert_id": plan.id, "status": plan.status,
            "target_ids": plan.target_ids, "writes": _plan_writes(plan),
        })
        self._rt._publish_event(state, {"type": "runtime_status", "status": "waiting_user"})
        try:
            decision = await self._await_decision(wait, req_path)
            if decision != "revert":
                service.forget_plan(plan.id)
                if decision == "cancel":
                    state.closing_text = REVERT_DECLINED_TEXT
                return f"Not reverted ({'declined' if decision == 'cancel' else decision})."
            # /confirm_revert runs the revert and always settles the outcome.
            outcome = await asyncio.shield(wait.outcome)
            if outcome["status"] != "reverted":
                return f"Not reverted (conflict). {outcome['message']}"
            ids = [w["write_id"] for w in outcome["writes"]]
            return f"Reverted write {write_id} ({len(ids)} write(s) undone: {', '.join(ids)})."
        finally:
            self._revert_waits.pop(key, None)
            state.pending_revert_id = None
            if not state.cancelled:
                self._rt._publish_event(state, {"type": "runtime_status", "status": "running"})

    async def _await_decision(self, wait: _Wait, req_path: Optional[Path]) -> str:
        """The user's answer, or "timeout" once CONFIRM_TIMEOUT_SECS pass or the agent stops waiting.
        Settling the decision future here also closes it to a late answer."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + CONFIRM_TIMEOUT_SECS
        while not wait.decision.done():
            remaining = deadline - loop.time()
            if remaining <= 0 or (req_path is not None and not req_path.exists()):
                wait.decision.set_result("timeout")
                break
            await asyncio.wait([wait.decision], timeout=min(_POLL_SECS, remaining))
        return wait.decision.result()

    def cancel_waits(self, task_id: str) -> None:
        """Answer every confirmation this session waits on with "cancelled" (pending writes get discarded)."""
        for wait in [*self._write_waits.values(), *self._revert_waits.values()]:
            if wait.task_id == task_id and not wait.decision.done():
                wait.decision.set_result("cancelled")

    # ---- user side (API) ----

    async def confirm_write(self, task_id: str, write_id: str, decision: str) -> dict[str, Any]:
        """KeyError: no such session or it is not waiting on this write. ValueError: already decided.
        WriteConflict: approved but the data changed since the preview (nothing applied)."""
        state = self._rt._sessions.get(task_id)
        if state is None:
            raise KeyError(f"no session for task {task_id}")
        source = state.data_session.source
        wait = self._write_waits.get((source.id, write_id))
        if wait is None or wait.task_id != task_id:
            if state.data_session.writable:
                try:
                    rec = service_for(source).log.get(write_id)
                except KeyError:
                    rec = None
                if rec is not None and rec.task_id == task_id and rec.status != "pending":
                    raise ValueError(f"Write {write_id} is already {rec.status}.")
            raise KeyError(f"Write {write_id} is not waiting for confirmation in this session.")
        if wait.decision.done():
            raise ValueError(f"Write {write_id} is already decided.")
        wait.decision.set_result(decision)
        outcome = await asyncio.shield(wait.outcome)
        if outcome["status"] == "conflict":
            raise WriteConflict(outcome["message"])
        return {"write_id": write_id, **outcome}

    async def confirm_revert(self, source: DataSource, revert_id: str, decision: str) -> dict[str, Any]:
        """KeyError: unknown (or cancelled) plan. ValueError: already reverted or being reverted.
        WriteConflict: blocked, or the data changed since the plan (nothing reverted)."""
        service = service_for(source)
        key = (source.id, revert_id)
        if key in self._reverting:
            raise ValueError(f"Revert {revert_id} is already running.")
        if any(r["id"] == revert_id for r in service.log.reverts()):
            raise ValueError(f"Revert {revert_id} is already done.")
        plan = service.get_plan(revert_id)
        wait = self._revert_waits.get(key)
        if wait is not None and wait.decision.done():
            raise ValueError(f"Revert {revert_id} is already decided.")
        if decision == "cancel":
            service.forget_plan(revert_id)
            if wait is not None:
                wait.decision.set_result("cancel")
            return {"status": "cancelled", "revert_id": revert_id}
        if plan.status == "blocked":
            service.forget_plan(revert_id)
            raise WriteConflict(plan.reason)
        self._reverting.add(key)
        if wait is not None:
            wait.decision.set_result("revert")
        outcome: dict[str, Any] = {"status": "conflict", "message": "The revert did not finish."}
        try:
            records = await asyncio.to_thread(service.execute_revert, revert_id)
            outcome = {"status": "reverted", "revert_id": revert_id, "writes": [write_summary(r) for r in records]}
        except Exception as exc:
            outcome = {"status": "conflict", "message": str(exc)}
            raise
        finally:
            self._reverting.discard(key)
            service.forget_plan(revert_id)
            if wait is not None and not wait.outcome.done():
                wait.outcome.set_result(outcome)
        self._announce_revert(records, wait.task_id if wait is not None else None)
        return outcome

    def _announce_revert(self, records: list[WriteRecord], requester: Optional[str]) -> None:
        """Tell every live session that owns a reverted write (and the one that asked)."""
        ids = [r.id for r in records]
        owned: dict[str, list[str]] = {}
        for rec in records:
            owned.setdefault(rec.task_id, []).append(rec.id)
        recipients = list(owned) + ([requester] if requester and requester not in owned else [])
        for task_id in recipients:
            state = self._rt._sessions.get(task_id)
            if state is None:
                continue
            self._rt._publish_event(state, {"type": "write_reverted", "write_ids": ids})
            for write_id in owned.get(task_id, []):
                self._rt.add_trajectory_note(state, REVERT_NOTE.format(id=write_id))
