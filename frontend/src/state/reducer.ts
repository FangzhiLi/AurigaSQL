import { blockedRevertId, buildTimeline, isWriteEvent, type RawAgentEvent, type WriteEvent } from "../lib/buildTimeline";
import { conversationWorkId } from "../lib/conversationHistory";
import type { Action, AppState, Conversation, RevertOutcome, RevertPlan, WriteRejection, WriteSummary } from "./types";
import { normalizeSidebarWidth } from "../lib/sidebarWidth";
import { isLivePlan, isStale, toBlockedRows } from "../lib/writeState";
import { assignHistoryAvatar } from "../lib/historyAvatar";

function patch(
  state: AppState,
  id: string,
  fn: (c: Conversation) => Conversation,
): AppState {
  return {
    ...state,
    conversations: state.conversations.map((c) => (c.id === id ? fn(c) : c)),
  };
}

function isSubmitEvent(evt: RawAgentEvent) {
  return (
    evt.type === "adk_event" &&
    (evt.content?.parts ?? []).some((p) => p.type === "function_call" && p.name === "submit_sql")
  );
}

function statusFromEvents(events: RawAgentEvent[], fallback: Conversation["status"]): Conversation["status"] {
  if (events.some((evt) => evt.type === "error")) return "error";
  if (events.some((evt) => evt.type === "final_answer" || evt.type === "done" || isSubmitEvent(evt))) return "done";
  return events.length > 0 ? "active" : fallback;
}

function markWrites(
  writes: Record<string, WriteSummary>, ids: string[], status: WriteSummary["status"], reason?: string,
) {
  const next = { ...writes };
  for (const id of ids) if (next[id]) next[id] = { ...next[id], status, reason };
  return next;
}

/** A pk list from the wire, only when it is one (older payloads have none). */
function pkOf(value: unknown): { pk?: string[] } {
  return Array.isArray(value) && value.every((c) => typeof c === "string") ? { pk: value } : {};
}

function addOutcome(outcomes: RevertOutcome[] | undefined, outcome: RevertOutcome | undefined): RevertOutcome[] | undefined {
  if (!outcome || outcomes?.some((o) => o.revertId === outcome.revertId)) return outcomes;
  return [...(outcomes ?? []), outcome];
}

/** Sets a write's status from an event or snapshot, unless a newer status is already known. */
function setWrite(writes: Record<string, WriteSummary>, write: WriteSummary): Record<string, WriteSummary> {
  const known = writes[write.writeId];
  if (known && isStale(write.status, known.status)) return writes;
  return { ...writes, [write.writeId]: write };
}

function markWritesRanked(writes: Record<string, WriteSummary>, ids: string[], status: WriteSummary["status"]) {
  let next = writes;
  for (const id of ids) if (writes[id]) next = setWrite(next, { ...writes[id], status });
  return next;
}

type WriteState = Pick<Conversation, "writes" | "pendingRevert" | "writeRejections">;

/** Applies a stream event to the write state. Never touches the conversation status. */
function applyWriteEvent(c: Conversation, evt: RawAgentEvent): WriteState {
  const { writes, pendingRevert, writeRejections } = c;
  if (evt.type === "runtime_status") {
    // The agent resumes once a revert it proposed is settled (declined or timed out).
    const stale = evt.status === "running" && isLivePlan(pendingRevert) && !pendingRevert.startedByButton;
    return { writes, pendingRevert: stale ? null : pendingRevert, writeRejections };
  }
  if (!isWriteEvent(evt)) return { writes, pendingRevert, writeRejections };
  if (evt.type === "write_rejected") {
    const rejection: WriteRejection = {
      category: evt.category as WriteRejection["category"], rows: evt.rows ?? null, limit: evt.limit ?? null,
    };
    return { writes, pendingRevert, writeRejections: { ...writeRejections, [evt.turn]: rejection } };
  }
  switch (evt.type) {
    case "write_confirmation_request":
      return {
        pendingRevert,
        writes: setWrite(writes, {
          writeId: evt.write_id, turn: evt.turn, table: evt.table, kind: evt.kind,
          rowCount: evt.row_count, rows: evt.rows, status: "pending", ...pkOf(evt.pk),
        }),
      };
    case "write_applied": {
      const known = writes[evt.write_id];
      return {
        pendingRevert,
        writes: setWrite(writes, {
          writeId: evt.write_id, turn: evt.turn, table: evt.table, kind: evt.kind,
          rows: known?.rows ?? [], rowCount: evt.row_count, status: "applied", ...pkOf(known?.pk),
        }),
      };
    }
    case "write_discarded": {
      const known = writes[evt.write_id];
      return {
        pendingRevert,
        writes: known ? setWrite(writes, { ...known, status: "discarded", reason: evt.reason }) : writes,
      };
    }
    case "revert_confirmation_request": {
      const plan: RevertPlan = {
        revertId: evt.revert_id,
        sourceId: c.source?.id ?? "",
        status: evt.status,
        targetIds: evt.target_ids ?? [],
        writes: evt.writes.map((w) => ({
          writeId: w.write_id, threadLabel: w.thread_label, table: w.table, kind: w.kind, rows: w.rows, ...pkOf(w.pk),
        })),
        reason: "",
        startedByButton: false,
        blockedRows: [],
        sql: [],
        answering: false,
      };
      return { writes, pendingRevert: plan };
    }
    case "write_reverted":
      return {
        writes: markWritesRanked(writes, evt.write_ids, "reverted"),
        pendingRevert: pendingRevert?.writes.some((w) => evt.write_ids.includes(w.writeId)) ? null : pendingRevert,
      };
    case "revert_blocked": {
      const plan: RevertPlan = {
        revertId: blockedRevertId(evt.write_ids),
        sourceId: c.source?.id ?? "",
        status: "blocked",
        targetIds: evt.write_ids,
        writes: evt.write_ids.flatMap((id) => {
          const w = writes[id];
          return w ? [{ writeId: id, threadLabel: "", table: w.table, kind: w.kind, rows: w.rows, ...pkOf(w.pk) }] : [];
        }),
        reason: evt.reason,
        startedByButton: false,
        blockedRows: toBlockedRows(evt.rows),
        sql: Array.isArray(evt.sql) ? evt.sql : [],
        answering: false,
      };
      return { writes, pendingRevert: plan };
    }
  }
}

/** Folds the events a snapshot adds (those beyond what is already held) into the write state. */
function foldWriteEvents(c: Conversation, events: RawAgentEvent[]): WriteState {
  return events.slice(c.rawEvents.length).reduce<WriteState>(
    (acc, evt) => applyWriteEvent({ ...c, ...acc }, evt),
    { writes: c.writes, pendingRevert: c.pendingRevert, writeRejections: c.writeRejections },
  );
}

export function reducer(state: AppState, action: Action): AppState {
  switch (action.type) {
    case "SET_SIDEBAR_WIDTH": {
      const width = normalizeSidebarWidth(action.width);
      return state.sidebar_width === width ? state : { ...state, sidebar_width: width };
    }
    case "CHAT_SUBMITTED": {
      const conversation: Conversation = {
        id: action.id,
        provisional: true,
        database: "",
        databases: [],
        mode: "agent",
        canvasWorkId: null,
        parentThreadId: null,
        parentNodeId: null,
        title: action.title,
        summary: null,
        rawEvents: [],
        timeline: [],
        pendingQuestion: null,
        status: "starting",
        turnInFlight: true,
        sseConnected: false,
        error: null,
        createdAt: action.createdAt,
        writes: {},
        writeRejections: {},
        pendingRevert: null,
      };
      Object.assign(conversation, assignHistoryAvatar(state.conversations, conversation));
      return {
        ...state,
        conversations: [conversation, ...state.conversations],
        activeId: conversation.id,
        view: "result",
        canvasDb: null,
        currentCanvasWorkId: conversation.id,
        canvasScope: "all",
        entryMode: "agent",
        answerTarget: null,
      };
    }
    case "CHAT_SOURCE_SELECTED":
      return patch(state, action.id, (conversation) => ({
        ...conversation,
        source: action.source,
        sourceMismatch: undefined,
        database: action.source.display_name,
        databases: [action.source.display_name],
      }));
    case "CHAT_SOURCE_MISMATCH":
      return patch(state, action.id, (conversation) => ({ ...conversation, sourceMismatch: action.mismatch }));
    case "CHAT_START_DISCARDED": {
      const conversations = state.conversations.filter((c) => c.id !== action.id || !c.provisional);
      if (conversations.length === state.conversations.length) return state;
      const active = state.activeId === action.id;
      return {
        ...state,
        conversations,
        view: active ? "home" : state.view,
        activeId: active ? null : state.activeId,
        currentCanvasWorkId: state.currentCanvasWorkId === action.id ? null : state.currentCanvasWorkId,
        canvasDb: active ? null : state.canvasDb,
        entryMode: active ? "agent" : state.entryMode,
      };
    }
    case "CONVERSATION_STARTED": {
      const pending = state.conversations.find((c) => c.id === action.provisionalId && c.provisional);
      const conv: Conversation = {
        id: action.id,
        ...(action.temporary ? { temporary: true } : {}),
        source: action.source,
        database: action.database,
        databases: action.databases,
        mode: action.mode,
        canvasWorkId: action.temporary || action.mode === "workspace" ? action.canvasWorkId ?? action.id : null,
        parentThreadId: action.parentThreadId ?? null,
        parentNodeId: action.parentNodeId ?? null,
        canvasTone: action.canvasTone,
        title: action.title, // verbatim — buildNodes dedupes the SSE echo by exact match; display layers truncate visually
        summary: null,
        rawEvents: [],
        timeline: [],
        pendingQuestion: null,
        status: "starting",
        turnInFlight: false,
        sseConnected: false,
        error: null,
        createdAt: pending?.createdAt ?? action.createdAt,
        writes: {},
        writeRejections: {},
        pendingRevert: null,
      };
      Object.assign(conv, pending ? {
        historyAvatar: pending.historyAvatar, historyAvatarVariant: pending.historyAvatarVariant,
        historyAvatarShapes: pending.historyAvatarShapes,
      } : assignHistoryAvatar(state.conversations, conv));
      if (pending) {
        return {
          ...patch(state, pending.id, () => conv),
          activeId: state.activeId === pending.id ? conv.id : state.activeId,
          currentCanvasWorkId: state.currentCanvasWorkId === pending.id ? conv.id : state.currentCanvasWorkId,
          canvasDb: state.activeId === pending.id ? conv.database : state.canvasDb,
        };
      }
      if (conv.temporary) {
        return {
          ...state,
          view: action.mode === "workspace" ? "canvas" : "result",
          activeId: conv.id,
          conversations: [conv, ...state.conversations],
        };
      }
      return {
        ...state,
        // agent mode lands on the answer-first result page; canvas mode goes straight to canvas.
        // Embedded canvas starts the same real thread but stays on the home surface until expanded.
        view: action.preserveView ? state.view : action.mode === "agent" ? "result" : "canvas",
        activeId: conv.id,
        canvasDb: state.canvasDb ?? conv.database,
        currentCanvasWorkId: conv.canvasWorkId ?? conv.id,
        entryMode: action.mode,
        canvasScope: action.canvasScope ?? (action.mode === "agent" ? state.canvasScope : "all"),
        conversations: [conv, ...state.conversations],
      };
    }
    case "LOCAL_BRANCH_STARTED": {
      const conv: Conversation = {
        id: action.id,
        source: action.source,
        database: action.database,
        databases: action.databases,
        mode: "workspace",
        canvasWorkId: action.canvasWorkId ?? action.parentThreadId,
        parentThreadId: action.parentThreadId,
        parentNodeId: action.parentNodeId,
        canvasTone: action.canvasTone,
        title: action.title,
        summary: null,
        rawEvents: [],
        timeline: [],
        pendingQuestion: null,
        status: "active",
        turnInFlight: true,
        sseConnected: false,
        error: null,
        createdAt: action.createdAt,
        writes: {},
        writeRejections: {},
        pendingRevert: null,
      };
      Object.assign(conv, assignHistoryAvatar(state.conversations, conv));
      return {
        ...state,
        view: "canvas",
        activeId: conv.id,
        canvasDb: state.canvasDb ?? conv.database,
        currentCanvasWorkId: conv.canvasWorkId,
        canvasScope: action.canvasScope ?? "all",
        conversations: [conv, ...state.conversations],
      };
    }
    case "LOCAL_BRANCH_ANSWERED":
      return patch(state, action.id, (c) => ({
        ...c,
        timeline: [{ kind: "final", text: action.answer }],
        status: "done",
        turnInFlight: false,
        error: null,
      }));
    case "SSE_EVENT": {
      const conversation = state.conversations.find((c) => c.id === action.id);
      // A new EventSource replays the backend log after a page reload. Its
      // stable event index makes that replay idempotent with persisted history.
      if (action.eventIndex !== undefined && conversation && action.eventIndex < conversation.rawEvents.length) return state;
      if (action.event.type === "pending_question" || action.event.type === "clarification_request") {
        const question = action.event.type === "pending_question" ? action.event.text : action.event.question;
        return {
          ...patch(state, action.id, (c) => {
            if (c.status === "done" || c.status === "stopped") return c;
            const rawEvents: RawAgentEvent[] = c.pendingQuestion === question ? c.rawEvents
              : [...c.rawEvents, { type: "clarification_request", question }];
            return { ...c, rawEvents, timeline: buildTimeline(rawEvents), pendingQuestion: question, status: "waiting_user", turnInFlight: true };
          }),
          answerTarget: action.id,
        };
      }
      const evt = action.event as RawAgentEvent;
      if (isWriteEvent(evt)) {
        // Applied even after done/stopped (a cancel's write_discarded can trail `done`), and it
        // never reopens the conversation: only the write state changes.
        return patch(state, action.id, (c) => {
          const rawEvents = [...c.rawEvents, evt];
          return { ...c, ...applyWriteEvent(c, evt), rawEvents, timeline: buildTimeline(rawEvents) };
        });
      }
      const isDone = evt.type === "final_answer" || evt.type === "done" || isSubmitEvent(evt);
      const isError = evt.type === "error";
      return patch(state, action.id, (c) => {
        const rawEvents = [...c.rawEvents, evt];
        // Terminal states (one-shot "done", user "stopped") must not be reopened
        // by trailing events (submit ack, late-arriving tool output).
        const terminal = c.status === "done" || c.status === "stopped";
        const answered = evt.type === "clarification_answer";
        const running = evt.type === "runtime_status" && evt.status === "running";
        const finishesWithError = evt.type === "done" && c.rawEvents.at(-1)?.type === "error";
        const error = isError ? evt.message : finishesWithError ? c.error : null;
        const pendingQuestion = answered || running || isDone || isError ? null : c.pendingQuestion;
        const status = terminal ? c.status : isError || finishesWithError ? "error" : isDone ? "done" : pendingQuestion ? "waiting_user" : "active";
        return {
          ...c,
          rawEvents,
          timeline: buildTimeline(rawEvents),
          pendingQuestion,
          status,
          turnInFlight: isDone || isError || status === "done" || status === "stopped" ? false : running || c.turnInFlight,
          error,
          pendingRevert: applyWriteEvent(c, evt).pendingRevert,
        };
      });
    }
    case "SYNC_SESSION_STATE": {
      const snapshot = action.state;
      const events = Array.isArray(snapshot.agent_events) ? snapshot.agent_events as RawAgentEvent[] : [];
      const next = patch(state, action.id, (c) => {
        // Do not overwrite a newer SSE stream with an older HTTP snapshot.
        if (events.length < c.rawEvents.length) return c;
        const pendingQuestion = typeof snapshot.pending_question === "string" ? snapshot.pending_question : null;
        const stopped = snapshot._cancelled === true;
        const error = typeof snapshot.error === "string" ? snapshot.error : null;
        const done = snapshot.task_done === true;
        const running = snapshot.execution_status === "running";
        const status = stopped ? "stopped" : error ? "error" : done ? "done" : pendingQuestion ? "waiting_user" : running ? "active" : statusFromEvents(events, c.status);
        return {
          ...c, ...foldWriteEvents(c, events), rawEvents: events, timeline: buildTimeline(events),
          pendingQuestion: stopped || done || error ? null : pendingQuestion,
          status, error, turnInFlight: !stopped && !done && !error && (running || !!pendingQuestion || (snapshot.execution_status === "idle" && c.turnInFlight)),
        };
      });
      const restored = next.conversations.find((c) => c.id === action.id);
      return { ...next, answerTarget: restored?.pendingQuestion ? action.id : next.answerTarget === action.id ? null : next.answerTarget };
    }
    case "WRITES_SYNCED":
      return patch(state, action.id, (c) => ({
        ...c,
        writes: action.writes.reduce(setWrite, c.writes),
      }));
    case "WRITE_ANSWERED":
      return patch(state, action.id, (c) => ({
        ...c, writes: markWrites(c.writes, [action.writeId], action.status, action.reason),
      }));
    case "REVERT_PLANNED":
      return patch(state, action.id, (c) => ({ ...c, pendingRevert: action.plan }));
    case "REVERT_ANSWERING":
      return patch(state, action.id, (c) => c.pendingRevert
        ? { ...c, pendingRevert: { ...c.pendingRevert, answering: action.answering, error: undefined } } : c);
    case "REVERT_FAILED":
      return patch(state, action.id, (c) => c.pendingRevert
        ? { ...c, pendingRevert: { ...c.pendingRevert, answering: false, error: action.message } } : c);
    case "DISMISS_REVERT":
      return patch(state, action.id, (c) => (c.pendingRevert && !isLivePlan(c.pendingRevert) ? { ...c, pendingRevert: null } : c));
    case "REVERT_SETTLED": {
      const settled = patch(state, action.id, (c) => ({
        ...c,
        pendingRevert: null,
        revertOutcomes: action.reverted ? addOutcome(c.revertOutcomes, action.outcome) : c.revertOutcomes,
      }));
      if (!action.reverted || action.writeIds.length === 0) return settled;
      // A cascade reverts writes of other threads too; write ids are unique per source.
      return {
        ...settled,
        conversations: settled.conversations.map((c) =>
          c.id === action.id || (action.sourceId && c.source?.id === action.sourceId)
            ? { ...c, writes: markWritesRanked(c.writes, action.writeIds, "reverted") }
            : c),
      };
    }
    case "SOURCE_RESET":
      return {
        ...state,
        conversations: state.conversations.map((c) =>
          c.source?.id === action.sourceId ? { ...c, writes: markWritesRanked(c.writes, action.writeIds, "reset") } : c),
      };
    case "SYNC_AGENT_EVENTS":
      return patch(state, action.id, (c) => {
        if (action.events.length <= c.rawEvents.length) return c;
        const status = statusFromEvents(action.events, c.status);
        const errorEvent = action.events.find((evt) => evt.type === "error");
        return {
          ...c,
          ...foldWriteEvents(c, action.events),
          rawEvents: action.events,
          timeline: buildTimeline(action.events),
          status,
          turnInFlight: status === "done" || status === "error" || status === "stopped" ? false : c.turnInFlight,
          error: errorEvent && "message" in errorEvent ? errorEvent.message : c.error,
        };
      });
    case "SSE_STATUS":
      return patch(state, action.id, (c) => ({ ...c, sseConnected: action.connected }));
    case "TURN_SENT":
      // A new turn reopens the thread: clear the terminal "done"/"stopped" so
      // follow-up events flow in again (status settles via the next SSE event).
      return patch(state, action.id, (c) => ({
        ...c,
        turnInFlight: true,
        status: c.status === "done" || c.status === "stopped" ? "active" : c.status,
        error: null,
      }));
    case "TURN_DONE":
      return patch(state, action.id, (c) => ({ ...c, turnInFlight: false }));
    case "TURN_STOPPED":
      return patch(state, action.id, (c) => ({
        ...c,
        status: "stopped",
        turnInFlight: false,
        pendingQuestion: null,
      }));
    case "SET_SUMMARY":
      return patch(state, action.id, (c) => ({ ...c, summary: action.summary }));
    case "ANSWER_SENT": {
      const next = patch(state, action.id, (c) => ({ ...c, pendingQuestion: null, status: c.status === "waiting_user" ? "active" : c.status }));
      return state.answerTarget === action.id ? { ...next, answerTarget: null } : next;
    }
    case "CONV_ERROR":
      return patch(state, action.id, (c) => ({ ...c, error: action.message, status: "error", turnInFlight: false }));
    case "SESSION_NOT_FOUND":
      return patch(state, action.id, (c) => {
        if (c.status === "done" || c.status === "stopped") return { ...c, sseConnected: false };
        return { ...c, sseConnected: false, error: action.message, status: "error", turnInFlight: false };
      });
    case "DELETE_CONVERSATION": {
      const conversations = state.conversations.filter((c) => c.id !== action.id);
      const wasActive = state.activeId === action.id;
      const deletedConversation = state.conversations.find((c) => c.id === action.id) ?? null;
      if (deletedConversation?.temporary) {
        return {
          ...state,
          conversations,
          view: wasActive ? "home" : state.view,
          activeId: wasActive ? null : state.activeId,
          answerTarget: state.answerTarget === action.id ? null : state.answerTarget,
        };
      }
      // Deleting the focused thread of a canvas keeps that canvas open: on one of its
      // other threads, or empty once its last thread is gone. Elsewhere the next chat opens.
      const deletedWorkId = deletedConversation ? conversationWorkId(state.conversations, deletedConversation) : null;
      const stayOnCanvas = wasActive && state.view === "canvas" && deletedWorkId !== null && conversations.length > 0;
      const sameCanvasNext = stayOnCanvas
        ? conversations.find((c) => !c.temporary && conversationWorkId(conversations, c) === deletedWorkId) ?? null
        : null;
      if (stayOnCanvas) {
        return {
          ...state,
          conversations,
          activeId: sameCanvasNext?.id ?? null,
          answerTarget: state.answerTarget === action.id ? null : state.answerTarget,
          // An empty canvas still needs a name to render under.
          canvasDb: sameCanvasNext?.database ?? state.canvasDb ?? deletedConversation?.database ?? null,
          currentCanvasWorkId: deletedWorkId,
        };
      }
      const nextActiveId = wasActive ? conversations[0]?.id ?? null : state.activeId;
      const nextActiveConversation = nextActiveId
        ? conversations.find((c) => c.id === nextActiveId) ?? null
        : null;
      return {
        ...state,
        conversations,
        activeId: nextActiveId,
        answerTarget: state.answerTarget === action.id ? null : state.answerTarget,
        view:
          conversations.length === 0
            ? "home"
            : state.view,
        canvasDb:
          state.canvasDb === deletedConversation?.database
            ? conversations[0]?.database ?? null
            : state.canvasDb,
        currentCanvasWorkId: wasActive && nextActiveConversation
          ? conversationWorkId(conversations, nextActiveConversation)
          : state.currentCanvasWorkId,
        canvasScope:
          conversations.length === 0
            ? "all"
            : wasActive && state.view === "canvas"
              ? "all"
              : state.canvasScope,
      };
    }
    case "NEW_FLOW":
      // A new chat leaves the previous canvas behind: opening Canvas next shows an empty board.
      return { ...state, view: "home", activeId: null, currentCanvasWorkId: null, canvasScope: "all", entryMode: "agent" };
    case "START_OVER_WORKSPACE": {
      return {
        ...state,
        view: action.view ?? "home",
        activeId: null,
        currentCanvasWorkId: action.canvasWorkId ?? null,
        canvasScope: "all",
        answerTarget: null,
        entryMode: "workspace",
      };
    }
    case "OPEN_WORKSPACE_SETUP":
      return {
        ...state,
        view: "workspace_setup",
        activeId: null,
        canvasScope: "all",
        answerTarget: null,
      };
    case "OPEN_CONVERSATION": {
      const conv = state.conversations.find((c) => c.id === action.id);
      if (!conv) return state;
      const view = action.view ?? (state.view === "canvas" ? "canvas" : "result");
      return {
        ...state,
        view,
        activeId: action.id,
        currentCanvasWorkId: conv.temporary ? state.currentCanvasWorkId : conversationWorkId(state.conversations, conv),
        canvasDb: conv.temporary ? state.canvasDb : conv.database,
        canvasScope: "all",
        entryMode: view === "canvas" ? "workspace" : "agent",
        answerTarget: conv.pendingQuestion ? conv.id : null,
      };
    }
    case "OPEN_WORKSPACE": {
      const activeWorkspace = action.preserveActiveThread
        ? state.conversations.find((c) => c.id === state.activeId) ??
          state.conversations.find((c) => state.currentCanvasWorkId &&
            conversationWorkId(state.conversations, c) === state.currentCanvasWorkId)
        : null;
      return {
        ...state,
        view: "canvas",
        activeId: activeWorkspace ? activeWorkspace.id : null,
        canvasDb: activeWorkspace ? activeWorkspace.database : action.database,
        currentCanvasWorkId: activeWorkspace
          ? conversationWorkId(state.conversations, activeWorkspace)
          : state.currentCanvasWorkId,
        canvasScope: "all",
        answerTarget: null,
        entryMode: "workspace",
      };
    }
    case "SET_VIEW": {
      const active = state.conversations.find((c) => c.id === state.activeId);
      return {
        ...state,
        view: action.view,
        canvasScope: action.view === "canvas" ? action.canvasScope ?? state.canvasScope : state.canvasScope,
        canvasDb: action.view === "canvas" && active && !active.temporary ? active.database : state.canvasDb,
        currentCanvasWorkId: action.view === "canvas" && active && !active.temporary
          ? conversationWorkId(state.conversations, active)
          : state.currentCanvasWorkId,
        entryMode: action.view === "canvas" ? "workspace" : action.view === "result" ? "agent" : state.entryMode,
      };
    }
    case "SET_ANSWER_TARGET":
      return { ...state, answerTarget: action.id };
    case "SET_ENTRY_MODE":
      return { ...state, entryMode: action.mode };
  }
}
