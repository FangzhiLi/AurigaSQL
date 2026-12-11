"""Session runtime that adapts the reusable SQL Agent to the AurigaSQL API."""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import json
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

# Support direct module execution when PYTHONPATH is not configured.
REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = REPO_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

# The agent imports psycopg v3, but its used API is compatible with psycopg2.
try:
    import psycopg  # type: ignore  # noqa: F401
except Exception:
    try:
        import psycopg2  # type: ignore
        from psycopg2 import sql as psycopg2_sql  # type: ignore

        psycopg2.sql = psycopg2_sql
        sys.modules.setdefault("psycopg", psycopg2)
        sys.modules.setdefault("psycopg.sql", psycopg2_sql)
    except Exception:
        pass

from dbagent.agents.dbtools import database_connection_scope
from dbagent.agents.interaction_tools import ASK_IPC_TIMEOUT_SECS, ASK_STUB_RESPONSE
from dbagent.agents.sql_agent import SQLAgent
from dbagent.config import AgentConfig
from dbagent.connectors.base import LLMConnector, LLMResponse, UsageStats

from runtime.events import EventBus
from runtime.small_model import MAX_OUTPUT_TOKENS, QUESTION_LABEL, SAMPLING, closing_text, fit_messages, tools_for
from runtime.sql_text import is_sql
from runtime.trajectory_adapter import final_answer_events, trajectory_to_agent_events
from runtime.writes_bridge import WriteBridge
from data.engines.models import DataSourceSession
from data.engines.session import cleanup_data_session, execute_final_sql
from data.scope import source_dir, source_key
from shared import local_model
from shared.config import LOGS_DIR
from shared.filelock import replace_file
from shared.llm_compat import UserFacingLLMError, friendly_llm_error, llm_call_kwargs
from shared.model_registry import get_spec, resolve_credentials
from shared.ollama import warn_if_near_context_limit
from shared.threads import in_thread
from shared.users import User, require_user

logger = logging.getLogger(__name__)


_FENCED_SQL_RE = re.compile(
    r"```[ \t]*(?:sql|postgresql|postgres|mysql|sqlite|duckdb)\b[^\r\n]*[\r\n]?(.*?)```",
    re.IGNORECASE | re.DOTALL,
)
_SQL_START_RE = re.compile(r"\b(?:SELECT|WITH|EXPLAIN)\b", re.IGNORECASE)
TEMPORARY_CHAT_IDLE_SECONDS = 24 * 60 * 60
# Closes a run the user stopped: after its current tool calls, or in place of the model reply it was waiting for.
STOPPED_TEXT = "The user stopped this turn."
# How long a new message waits for a stopped turn that is still finishing a step it cannot cut short.
STOPPING_TURN_WAIT_SECS = 10.0
# A turn keeps its thread while it waits for the user (up to 10 minutes), so turns have threads of
# their own: people who are thinking must not block everyone else's requests.
MAX_TURNS = max(1, int(os.getenv("AURIGASQL_MAX_TURNS", "").strip() or 64))


def extract_executable_sql(*candidates: str) -> str:
    """Extract host-executable SQL from agent output."""
    for text in candidates:
        if not text:
            continue
        match = _FENCED_SQL_RE.search(text)
        if match:
            return match.group(1).strip()
    for text in candidates:
        if not text:
            continue
        for match in _SQL_START_RE.finditer(text):
            rest = text[match.start():].strip()
            if is_sql(rest):
                return rest
    return ""


class TurnStop:
    """Lets Stop end a turn's model call at once instead of after the model replies.

    The agent runs in a worker thread. Its model calls run on the event loop, where
    cancelling one also closes the request.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._lock = threading.Lock()
        self._stopped = False
        self._call: Optional[concurrent.futures.Future[Any]] = None

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            call = self._call
        if call is not None:
            call.cancel()

    def run(self, make_call: Callable[[], Any]) -> Any:
        """Run the coroutine make_call() returns on the event loop; None once stopped. Worker thread only."""
        with self._lock:
            if self._stopped:
                return None
            call = asyncio.run_coroutine_threadsafe(make_call(), self._loop)
            self._call = call
        try:
            return call.result()
        except concurrent.futures.CancelledError:
            if self._stopped:
                return None
            raise
        finally:
            with self._lock:
                self._call = None


class RegistryLiteLLMConnector(LLMConnector):
    """LiteLLM connector backed by the BFF's frontend model registry."""

    def __init__(
        self, model_id: Optional[str], *, temporary: bool = False, stop: Optional[TurnStop] = None,
        user: Optional[User] = None,
    ) -> None:
        import litellm

        self._litellm = litellm
        self.spec = get_spec(model_id, user) if user else get_spec(model_id)
        self.provider_name = self.spec.provider
        self.model_name = self.spec.litellm_model
        self.temporary = temporary
        self.stop = stop

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.spec.litellm_model,
            "messages": messages,
            "tools": tools or None,
            "temperature": 0.0,
            "max_tokens": self.spec.max_tokens,
            "num_retries": 0,
            **llm_call_kwargs(self.spec.litellm_model, api_base=self.spec.api_base),
        }
        kwargs.update(resolve_credentials(self.spec))
        if self.temporary:
            kwargs["no-log"] = True
            kwargs["caching"] = False
        local = local_model.is_local(self.spec.litellm_model, self.spec.api_base)
        if local:
            kwargs.update(
                SAMPLING, messages=fit_messages(messages), tools=tools_for(messages, tools) or None, max_tokens=MAX_OUTPUT_TOKENS,
            )
            self._wait_for_local_model()
        try:
            if self.stop is None:
                response = self._litellm.completion(**kwargs)
            else:
                response = self.stop.run(lambda: self._litellm.acompletion(**kwargs))
                if response is None:
                    # Stopped: end the run the way a stop after tool calls does.
                    return LLMResponse(STOPPED_TEXT, "stop", {"role": "assistant", "content": STOPPED_TEXT})
        except Exception as exc:
            raise UserFacingLLMError(
                friendly_llm_error(
                    exc, provider=self.spec.provider, model=self.spec.litellm_model, api_base=self.spec.api_base,
                    shared=self.spec.shared,
                )
            ) from exc
        warn_if_near_context_limit(self.spec.litellm_model, self.spec.api_base, response)
        message = response.choices[0].message
        usage = response.usage
        usage_details = getattr(usage, "completion_tokens_details", None) if usage else None
        raw_message = message.model_dump(exclude_none=True)
        closing = closing_text(messages, raw_message, response.choices[0].finish_reason == "length") if local else None
        if closing is not None:
            raw_message = {"role": "assistant", "content": closing}
        return LLMResponse(
            content=raw_message.get("content") or "",
            finish_reason=response.choices[0].finish_reason if closing is None else "stop",
            raw_message=raw_message,
            tool_calls=raw_message.get("tool_calls") or [],
            usage=UsageStats(
                prompt_tokens=getattr(usage, "prompt_tokens", None) if usage else None,
                completion_tokens=getattr(usage, "completion_tokens", None) if usage else None,
                reasoning_tokens=getattr(usage_details, "reasoning_tokens", None),
                total_tokens=getattr(usage, "total_tokens", None) if usage else None,
            ),
            raw_response=response.model_dump(),
        )

    def _wait_for_local_model(self) -> None:
        try:
            if self.stop is None:
                local_model.start()
            else:
                self.stop.run(lambda: asyncio.to_thread(local_model.start))
        except (OSError, RuntimeError) as exc:
            raise UserFacingLLMError(local_model.NOT_WORKING) from exc


@dataclass
class SessionState:
    task_id: str
    data_session: DataSourceSession
    user_query: str
    model: Optional[str]
    parent_context: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    trajectory: list[dict[str, Any]] = field(default_factory=list)
    agent_events: list[dict[str, Any]] = field(default_factory=list)
    running: bool = False
    done: bool = False
    cancelled: bool = False
    error: Optional[str] = None
    final_text: str = ""
    final_sql: str = ""
    final_result: str = ""
    ipc_dir: Optional[Path] = None
    pending_question: Optional[str] = None
    pending_answer: Optional[asyncio.Future[str]] = None
    temporary: bool = False
    user: Optional[User] = None  # who started it, in multi-user mode
    discard_requested: bool = False
    expiry: Optional[asyncio.TimerHandle] = None
    turn: int = -1  # index of the current (or last) turn; run_turn makes the first one 0
    pending_write_id: Optional[str] = None
    pending_revert_id: Optional[str] = None
    pending_notes: list[dict[str, Any]] = field(default_factory=list)  # added to trajectory after the running turn
    # Set when the user declines a write or revert: the turn ends with this text after the tool call,
    # without asking the model again.
    closing_text: Optional[str] = None
    stop: Optional[TurnStop] = None  # the running turn's
    idle: asyncio.Event = field(default_factory=asyncio.Event)  # set while no turn runs

    def __post_init__(self) -> None:
        self.idle.set()


class DbAgentRuntime:
    def __init__(self) -> None:
        self.event_bus = EventBus()
        self._sessions: dict[str, SessionState] = {}
        self._lock = asyncio.Lock()
        self.writes = WriteBridge(self)
        self._turn_threads = concurrent.futures.ThreadPoolExecutor(MAX_TURNS, thread_name_prefix="agent-turn")

    async def init_session(
        self,
        *,
        task_id: str,
        data_session: DataSourceSession,
        user_query: str,
        model: Optional[str],
        parent_context: Optional[str] = None,
        temporary: bool = False,
        user: Optional[User] = None,
    ) -> dict[str, Any]:
        user = require_user(user)
        async with self._lock:
            state = SessionState(
                task_id=task_id,
                data_session=data_session,
                user_query=user_query,
                model=model,
                parent_context=parent_context,
                temporary=temporary,
                user=user,
            )
            self._sessions[task_id] = state
            if temporary:
                self._schedule_temporary_expiry(state)
        return {
            "task_id": task_id,
            "mode": "dbagent",
            "session_id": task_id,
            "agent_available": True,
            "adk_available": True,
        }

    async def run_turn(
        self,
        *,
        task_id: str,
        message: str,
        model: Optional[str] = None,
    ) -> dict[str, Any]:
        state = self._sessions.get(task_id)
        if state is None:
            raise KeyError(f"no session for task {task_id}")
        if state.running and state.cancelled:
            # A stopped turn ends within moments, unless a step it cannot cut short is still running.
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(state.idle.wait(), STOPPING_TURN_WAIT_SECS)
            state = self._sessions.get(task_id)
            if state is None:
                raise KeyError(f"no session for task {task_id}")
        if state.running:
            raise ValueError("A turn is already running for this session")
        if model:
            state.model = model
        if state.expiry is not None:
            state.expiry.cancel()
            state.expiry = None
        state.cancelled = False
        state.done = False
        state.error = None
        state.closing_text = None
        state.running = True
        state.idle.clear()
        state.stop = TurnStop(asyncio.get_running_loop())
        state.turn += 1
        user_evt = {"type": "user_message", "text": message}
        self._publish_event(state, user_evt)
        self._publish_event(state, {"type": "runtime_status", "status": "running"})

        stop_aux = asyncio.Event()
        ipc_task: Optional[asyncio.Task[None]] = None
        loop = asyncio.get_running_loop()

        def publish_item(item: dict[str, Any]) -> None:
            self._publish_trajectory_items(state, [item])

        def on_trajectory_item(item: dict[str, Any]) -> None:
            # The agent runs in a worker thread; publish on the event-loop thread
            # so subscribers receive ordered events regardless of file logging.
            loop.call_soon_threadsafe(publish_item, item)

        schema_step_id = f"schema-{len(state.agent_events)}"

        def publish_progress(phase: str, detail: str | None) -> None:
            if not state.cancelled:
                if phase in {"reading_schema", "schema_ready", "schema_failed"}:
                    self._publish_event(state, {
                        "type": "schema_inspection", "id": schema_step_id,
                        "status": {"reading_schema": "started", "schema_ready": "completed", "schema_failed": "failed"}[phase],
                        **({"error" if phase == "schema_failed" else "schema": detail} if detail is not None else {}),
                    })
                else:
                    self._publish_event(state, {"type": "runtime_status", "status": "running", "phase": phase})

        def on_progress(phase: str, detail: str | None) -> None:
            loop.call_soon_threadsafe(publish_progress, phase, detail)

        try:
            ask_callback = None
            if state.temporary:
                def ask_callback(question: str) -> str:
                    future = asyncio.run_coroutine_threadsafe(self._request_user_answer(state, question), loop)
                    try:
                        return future.result(timeout=ASK_IPC_TIMEOUT_SECS)
                    except TimeoutError:
                        future.cancel()
                        return ASK_STUB_RESPONSE

            else:
                state.ipc_dir = self._ipc_dir_for_task(task_id)
                ipc_task = asyncio.create_task(self._bridge_ipc_requests(state, stop_aux))
            try:
                output = await loop.run_in_executor(
                    self._turn_threads, self._run_agent_sync, state, message, ask_callback, on_trajectory_item, on_progress
                )
            finally:
                # A run that ends at once gets here before its last steps are published; let those go first.
                await asyncio.sleep(0)
            stop_aux.set()
            if ipc_task:
                await ipc_task
            state.trajectory = list(output.trajectory or [])

            state.final_text = output.final_text or ""
            state.final_sql = extract_executable_sql(output.final_sql or "", state.final_text)
            if state.final_sql and not state.cancelled:
                self._publish_event(state, {"type": "runtime_status", "status": "running", "phase": "preparing_result"})
                state.final_result = await self._execute_final_sql(task_id, state.final_sql)
                for evt in final_answer_events(state.final_sql, state.final_result, state.final_text):
                    self._publish_event(state, evt)
            elif not state.cancelled:
                self._publish_event(state, {"type": "final_answer", "text": state.final_text, "sql": None, "result": None})
                self._publish_event(state, {"type": "done"})
            state.done = True
            response = "Cancelled." if state.cancelled else state.final_text or state.final_result or "Done."
        except Exception as exc:
            stop_aux.set()
            if state.pending_answer and not state.pending_answer.done():
                state.pending_answer.set_result("The agent stopped before this question could be answered.")
            if ipc_task:
                await ipc_task
            if isinstance(exc, UserFacingLLMError):
                logger.warning("agent llm call failed task_id=%s: %s", task_id, exc.__cause__)
                state.error = exc.user_message
            else:
                state.error = f"{type(exc).__name__}: {exc}"
            state.done = True
            for evt in [{"type": "error", "message": state.error}, {"type": "done"}]:
                self._publish_event(state, evt)
            response = state.error
        finally:
            stop_aux.set()
            if state.pending_answer and not state.pending_answer.done():
                state.pending_answer.set_result("The request was stopped before an answer was provided.")
            state.pending_question = None
            state.pending_answer = None
            state.running = False
            state.stop = None
            state.idle.set()
            state.trajectory.extend(state.pending_notes)
            state.pending_notes.clear()
            snapshot = self.public_state(task_id) if state.temporary or state.discard_requested else None
            if state.discard_requested:
                self.cleanup(task_id)
            elif state.temporary:
                self._schedule_temporary_expiry(state)

        return {
            "task_id": task_id,
            "mode": "dbagent",
            "session_id": task_id,
            "response": response,
            "state": snapshot if snapshot is not None else self.public_state(task_id),
            "agent_available": True,
            "adk_available": True,
        }

    def request_cancel(self, task_id: str) -> bool:
        state = self._sessions.get(task_id)
        if state is None:
            return False
        state.cancelled = True
        state.done = True
        if state.stop is not None:
            state.stop.stop()
        if state.pending_answer and not state.pending_answer.done():
            state.pending_answer.set_result("The user cancelled the request.")
        self.writes.cancel_waits(task_id)
        self._publish_event(state, {"type": "done"})
        return True

    async def confirm_write(self, task_id: str, write_id: str, decision: str) -> dict[str, Any]:
        return await self.writes.confirm_write(task_id, write_id, decision)

    async def confirm_revert(self, source: Any, revert_id: str, decision: str) -> dict[str, Any]:
        return await self.writes.confirm_revert(source, revert_id, decision)

    def add_trajectory_note(self, state: SessionState, text: str) -> None:
        """Add a user-role note to the agent's memory; a running turn gets it once it ends."""
        note = {"role": "user", "content": text}
        (state.pending_notes if state.running else state.trajectory).append(note)

    async def answer_user(self, task_id: str, answer: str) -> bool:
        state = self._sessions.get(task_id)
        if state is None:
            raise KeyError(f"no session for task {task_id}")
        if state.pending_answer is None or state.pending_answer.done():
            return False
        self._publish_event(state, {"type": "clarification_answer", "answer": answer})
        state.pending_question = None
        self._publish_event(state, {"type": "runtime_status", "status": "running"})
        state.pending_answer.set_result(answer)
        return True

    def public_state(self, task_id: str) -> dict[str, Any]:
        state = self._sessions.get(task_id)
        if state is None:
            raise KeyError(f"no session for task {task_id}")
        return {
            "task_id": state.task_id,
            "source": state.data_session.public_source(),
            "db_name": state.data_session.source.display_name,
            "db_names": [state.data_session.source.display_name],
            "user_query": state.user_query,
            "agent_events": state.agent_events,
            "adk_events": state.agent_events,
            "tool_trajectory": state.trajectory,
            "task_done": state.done,
            "_cancelled": state.cancelled,
            "_freechat": True,
            "_last_sql_raw": state.final_sql,
            "_freechat_result": state.final_result,
            "pending_question": state.pending_question,
            "pending_write_id": state.pending_write_id,
            "pending_revert_id": state.pending_revert_id,
            "turn": state.turn,
            "execution_status": (
                "stopped" if state.cancelled else
                "error" if state.error else
                "done" if state.done else
                "waiting_user" if state.pending_question or state.pending_write_id or state.pending_revert_id else
                "running" if state.running else "idle"
            ),
            "error": state.error,
        }

    def source_busy(self, key: str) -> bool:
        """`key` is data.scope.source_key(source). True while a chat on this source is running or a write/revert on it awaits confirmation."""
        if any(s.running and source_key(s.data_session.source) == key for s in self._sessions.values()):
            return True
        waits = (*self.writes._write_waits, *self.writes._revert_waits)
        return any(wait[0] == key for wait in waits)

    def source_stopping(self, key: str) -> bool:
        """True when the source is busy only because a chat the user stopped is still finishing its last step."""
        on_source = [s for s in self._sessions.values() if s.running and source_key(s.data_session.source) == key]
        waits = (*self.writes._write_waits, *self.writes._revert_waits)
        if not on_source or any(wait[0] == key for wait in waits):
            return False
        return all(s.cancelled for s in on_source)

    def has_session(self, task_id: str) -> bool:
        return task_id in self._sessions

    def owned_by(self, task_id: str, user: User) -> bool:
        state = self._sessions.get(task_id)
        return state is not None and state.user is not None and state.user.id == user.id

    def session_response(self, task_id: str) -> dict[str, Any]:
        return {"task_id": task_id, "mode": "dbagent", "state": self.public_state(task_id)}

    def cleanup(self, task_id: str) -> None:
        state = self._sessions.get(task_id)
        if state is None:
            return
        if state.running:
            # Stop the turn first (this also discards a pending write); run_turn cleans up when it ends.
            state.discard_requested = True
            self.request_cancel(task_id)
            return
        self._sessions.pop(task_id)
        if state.expiry is not None:
            state.expiry.cancel()
        cleanup_data_session(state.data_session)

    def _schedule_temporary_expiry(self, state: SessionState) -> None:
        state.expiry = asyncio.get_running_loop().call_later(TEMPORARY_CHAT_IDLE_SECONDS, self.cleanup, state.task_id)

    def _run_agent_sync(
        self, state: SessionState, message: str,
        ask_callback: Callable[[str], str] | None = None,
        on_trajectory_item: Callable[[dict[str, Any]], None] | None = None,
        on_progress: Callable[[str, str | None], None] | None = None,
    ):
        connector = RegistryLiteLLMConnector(state.model, temporary=state.temporary, stop=state.stop, user=state.user)
        agent = SQLAgent(
            connector,
            AgentConfig(max_steps=30),
        )
        prompt = self._build_prompt(state, message)
        run_config = state.data_session.run_config
        with database_connection_scope(run_config.db_type, run_config.db_path):
            persist_agent_logs = not state.temporary and os.getenv("AURIGASQL_ENABLE_LLM_LOGGER", "").lower() == "true"
            kwargs: dict[str, Any] = {
                "ipc_dir": str(state.ipc_dir) if state.ipc_dir else None,
                "enable_writes": state.data_session.writable,
            }
            if run_config.kb_entries is not None or run_config.column_meanings is not None:
                kwargs.update(
                    {
                        "kb_entries": run_config.kb_entries,
                        "column_meanings": run_config.column_meanings,
                    }
                )
            return agent.run(
                prompt=prompt,
                db_type=run_config.db_type,
                db_path=run_config.db_path,
                log_dir=self._log_dir_for_task(state.task_id) if persist_agent_logs else None,
                task_id=None if state.temporary else state.task_id,
                resume_messages=state.trajectory or None,
                ask_callback=ask_callback,
                on_trajectory_item=on_trajectory_item,
                on_progress=on_progress,
                stop_after_tools=lambda: STOPPED_TEXT if state.cancelled else state.closing_text,
                **kwargs,
            )

    def _build_prompt(self, state: SessionState, message: str) -> str:
        run_config = state.data_session.run_config
        has_knowledge = run_config.kb_entries is not None or run_config.column_meanings is not None
        parts = [
            run_config.prompt_prefix,
            "Answer the user's natural-language data question by inspecting the live database and producing SQL.",
            "If the request is ambiguous, use the ask tool to request one focused clarification from the user.",
            "Run and validate your SQL before finalizing it.",
            "The final answer must contain only one SQL query in a single fenced code block like ```sql ... ```, with no explanation before or after it.",
        ]
        if has_knowledge:
            parts.insert(
                2,
                "Use the column-meaning and external-knowledge tools when they can clarify the schema or business terminology.",
            )
        if state.parent_context:
            parts.append(f"Parent canvas context:\n{state.parent_context}")
        parts.append(f"{QUESTION_LABEL}{message}")
        return "\n\n".join(parts)

    def _log_dir_for_task(self, task_id: str) -> Path:
        return self._task_dir("dbagent_runs", task_id)

    def _ipc_dir_for_task(self, task_id: str) -> Path:
        return self._task_dir("dbagent_ipc", task_id)

    def _task_dir(self, kind: str, task_id: str) -> Path:
        path = source_dir(self._sessions[task_id].data_session.source, "logs", LOGS_DIR) / kind / task_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _publish_event(self, state: SessionState, event: dict[str, Any]) -> None:
        index = len(state.agent_events)
        state.agent_events.append(event)
        self.event_bus.publish(state.task_id, event, index)

    def _publish_trajectory_items(
        self,
        state: SessionState,
        items: list[dict[str, Any]],
    ) -> None:
        for evt in trajectory_to_agent_events(items):
            if state.cancelled:
                break
            self._publish_event(state, evt)

    async def _bridge_ipc_requests(self, state: SessionState, stop_event: asyncio.Event) -> None:
        ipc_dir = state.ipc_dir
        if ipc_dir is None:
            return
        handled: set[str] = set()
        # Each request is handled in its own task so a write waiting for confirmation
        # does not stop the bridge from answering (or refusing) other requests.
        requests: list[asyncio.Task[None]] = []
        while not stop_event.is_set():
            for req_path in sorted(ipc_dir.glob("req_*.json")):
                if req_path.name in handled:
                    continue
                handled.add(req_path.name)
                requests.append(asyncio.create_task(self._handle_ipc_request(state, req_path, stop_event)))
            await asyncio.sleep(0.2)
        # The agent no longer waits: discard what is still pending, then let the handlers finish.
        self.writes.cancel_waits(state.task_id)
        for outcome in await asyncio.gather(*requests, return_exceptions=True):
            if isinstance(outcome, BaseException):
                logger.error("ipc request failed task_id=%s", state.task_id, exc_info=outcome)

    async def _handle_ipc_request(
        self, state: SessionState, req_path: Path, stop_event: Optional[asyncio.Event] = None
    ) -> None:
        try:
            payload = json.loads(req_path.read_text(encoding="utf-8"))
        except Exception:
            return
        token = req_path.stem.replace("req_", "", 1)
        resp_path = req_path.with_name(f"resp_{token}.json")
        kind = payload.get("kind")
        if kind == "ask":
            answer = await self._request_user_answer(state, str(payload.get("question") or ""), req_path)
            self._write_ipc_response(resp_path, {"answer": answer})
        elif kind == "write":
            message = await self.writes.handle_write(state, str(payload.get("sql") or ""), req_path, stop_event)
            self._write_ipc_response(resp_path, {"message": message})
        elif kind == "revert":
            message = await self.writes.handle_revert(state, str(payload.get("write_id") or ""), req_path, stop_event)
            self._write_ipc_response(resp_path, {"message": message})
        else:
            self._write_ipc_response(resp_path, {"error": f"Unsupported IPC request kind: {kind}"})

    async def _request_user_answer(self, state: SessionState, question: str, req_path: Optional[Path] = None) -> str:
        if state.cancelled:
            return "The user cancelled the request."
        loop = asyncio.get_running_loop()
        state.pending_question = question
        state.pending_answer = loop.create_future()
        self._publish_event(state, {"type": "clarification_request", "question": question})
        self._publish_event(state, {"type": "runtime_status", "status": "waiting_user"})
        try:
            # The agent's IPC ask tool removes its request when its own timeout
            # expires. Do not leave the host bridge waiting forever afterwards.
            while True:
                done, _ = await asyncio.wait([state.pending_answer], timeout=0.25)
                if done:
                    return state.pending_answer.result()
                if req_path is not None and not req_path.exists():
                    return "The clarification request expired."
        finally:
            state.pending_question = None
            state.pending_answer = None
            if not state.cancelled:
                self._publish_event(state, {"type": "runtime_status", "status": "running"})

    @staticmethod
    def _write_ipc_response(path: Path, payload: dict[str, Any]) -> None:
        tmp_path = path.with_suffix(path.suffix + ".tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        replace_file(tmp_path, path)

    async def _execute_final_sql(self, task_id: str, sql: str) -> str:
        state = self._sessions.get(task_id)
        if state is None:
            return f"SQL Error: no session for task {task_id}"
        return await in_thread(execute_final_sql, state.data_session, sql)
