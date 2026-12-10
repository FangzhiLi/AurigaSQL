import { useCallback, useRef, type Dispatch } from "react";
import { bff } from "../api/bff";
import type { EventStreamHandle } from "../api/eventStream";
import { isLivePlan, revertStateForTurn } from "../lib/writeState";
import { buildRounds } from "../lib/buildRounds";
import { revertPlacement } from "../lib/confirmNodes";
import { openTaskStream } from "../api/eventSocket";
import { isConnectionError } from "../api/requestErrors";
import type { Action, CanvasScope, Conversation, QueryMode, RevertOutcome, RevertPlan } from "./types";
import type { DataSource } from "../api/bff";
import type { CanvasToneId } from "../lib/canvasTones";

type BranchFrom = {
  parentThreadId: string;
  parentNodeId: string;
  parentContext?: string;
};

const SESSION_GONE_MESSAGE = "This session is no longer available. It may have been lost after a backend restart.";

type TaskStream = {
  handle?: EventStreamHandle;
  lastIndex: number;
  turn?: symbol;
};

/** The settled outcome of a confirmed revert: where its card was and how many rows came back. */
function revertOutcome(conv: Conversation, plan: RevertPlan | null, revertId: string, writeIds: string[], restoredRows: number): RevertOutcome {
  const rows = plan?.writes.reduce((sum, w) => sum + w.rows.length, 0) ?? 0;
  const rounds = buildRounds(conv);
  const turn = (plan && revertPlacement(plan, rounds)?.round) ?? Math.max(0, rounds.length - 1);
  return { revertId, turn, writeIds, restoredRows: restoredRows || rows, startedByButton: plan?.startedByButton ?? false };
}

function httpStatus(error: unknown): number | undefined {
  return error && typeof error === "object" && "status" in error ? Number((error as { status: unknown }).status) : undefined;
}

function isSessionNotFound(error: unknown): boolean {
  if (httpStatus(error) === 404) return true;
  const message = error instanceof Error ? error.message : String(error);
  return /^404(?:\s|:|$)/.test(message);
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

/** `getConversation` lets actions that need the conversation's source and writes read the current state. */
export function useChat(
  dispatch: Dispatch<Action>,
  getConversation?: (id: string) => Conversation | undefined,
  /** Called after a write is applied or a revert lands, so source change counts can refresh. */
  onSourcesChanged?: () => void,
) {
  const streams = useRef(new Map<string, TaskStream>());
  const sourcesChangedRef = useRef(onSourcesChanged);
  sourcesChangedRef.current = onSourcesChanged;

  const unsubscribe = useCallback(
    (taskId: string) => {
      const stream = streams.current.get(taskId);
      if (!stream?.handle) return;
      stream.handle.close();
      stream.handle = undefined;
      dispatch({ type: "SSE_STATUS", id: taskId, connected: false });
    },
    [dispatch],
  );

  const sessionNotFound = useCallback(
    (taskId: string) => {
      unsubscribe(taskId);
      dispatch({ type: "SESSION_NOT_FOUND", id: taskId, message: SESSION_GONE_MESSAGE });
    },
    [dispatch, unsubscribe],
  );

  const syncSession = useCallback(
    (taskId: string, stream: TaskStream, state: Record<string, unknown>) => {
      if (Array.isArray(state.agent_events)) {
        stream.lastIndex = Math.max(stream.lastIndex, state.agent_events.length - 1);
      }
      dispatch({ type: "SYNC_SESSION_STATE", id: taskId, state });
    },
    [dispatch],
  );

  const subscribe = useCallback(
    (taskId: string, after = -1, { probe = true } = {}) => {
      if (taskId.startsWith("local_")) return;
      const existing = streams.current.get(taskId);
      // A restored conversation is probed once. Sending a new turn can reopen it.
      if (existing && (existing.handle || probe)) return existing;
      const stream: TaskStream = { lastIndex: Math.max(after, existing?.lastIndex ?? -1) };
      streams.current.set(taskId, stream);
      stream.handle = openTaskStream(taskId, {
        onEvent: (event, eventIndex) => {
          stream.lastIndex = Math.max(stream.lastIndex, eventIndex);
          dispatch({ type: "SSE_EVENT", id: taskId, event, eventIndex });
          // submit_sql can set the UI to done before the final result arrives.
          if (event.type === "done") unsubscribe(taskId);
        },
        onDisconnect: () => dispatch({ type: "SSE_STATUS", id: taskId, connected: false }),
        onConnect: () => dispatch({ type: "SSE_STATUS", id: taskId, connected: true }),
        onNotFound: () => sessionNotFound(taskId),
      }, stream.lastIndex);

      if (probe) {
        const isCurrent = () => streams.current.get(taskId) === stream && stream.handle && !stream.turn;
        bff
          .session(taskId)
          .then(({ state }) => {
            if (!isCurrent()) return;
            syncSession(taskId, stream, state);
            if (state.task_done === true || state._cancelled === true) unsubscribe(taskId);
          })
          .catch((error) => {
            if (isCurrent() && isSessionNotFound(error)) sessionNotFound(taskId);
          });
      }
      return stream;
    },
    [dispatch, sessionNotFound, syncSession, unsubscribe],
  );

  const sendMessage = useCallback(
    (taskId: string, message: string, model?: string | null, after = -1) => {
      const stream = subscribe(taskId, after, { probe: false });
      if (!stream) return;
      dispatch({ type: "TURN_SENT", id: taskId });
      const turn = Symbol();
      stream.turn = turn;
      const isCurrent = () => streams.current.get(taskId) === stream && stream.turn === turn;
      const sentAfter = stream.lastIndex;
      /** The turn request failed on its way (a proxy timeout, a dropped connection), yet the
       *  backend may still be running the turn and streaming it: its session decides. */
      const checkBackend = (requestError: Error) => {
        bff
          .session(taskId)
          .then(({ state }) => {
            if (!isCurrent()) return;
            const events = Array.isArray(state.agent_events) ? state.agent_events.length : 0;
            const working = state.execution_status === "running" || state.execution_status === "waiting_user";
            // Still working: its events keep arriving on the open stream.
            if (working) return;
            if (events - 1 <= sentAfter) {
              dispatch({ type: "CONV_ERROR", id: taskId, message: requestError.message });
              return;
            }
            syncSession(taskId, stream, state);
            unsubscribe(taskId);
          })
          .catch((error) => {
            if (!isCurrent()) return;
            if (isSessionNotFound(error)) sessionNotFound(taskId);
            else dispatch({ type: "CONV_ERROR", id: taskId, message: requestError.message });
          });
      };
      bff
        .turn(taskId, message, "a-interact", model)
        .then(({ state }) => {
          if (!isCurrent()) return;
          syncSession(taskId, stream, state);
          if (typeof state.error === "string" && state.error.trim()) {
            dispatch({ type: "CONV_ERROR", id: taskId, message: state.error });
          } else {
            dispatch({ type: "TURN_DONE", id: taskId });
          }
          unsubscribe(taskId);
        })
        .catch((error) => {
          if (!isCurrent() || !stream.handle) return;
          if (isSessionNotFound(error)) {
            sessionNotFound(taskId);
          } else if (isConnectionError(error)) {
            checkBackend(error);
          } else {
            dispatch({ type: "CONV_ERROR", id: taskId, message: errorMessage(error) });
          }
        });
    },
    [dispatch, sessionNotFound, subscribe, syncSession, unsubscribe],
  );

  /** Home composer submit: start free-chat session, subscribe, fire first turn.
   *  The first turn message stays the raw query so the SSE echo still matches
   *  the title for root-node dedupe. */
  const startConversation = useCallback(
    async (
      source: DataSource,
      query: string,
      mode: QueryMode,
      model?: string | null,
      branchFrom?: BranchFrom | null,
      canvasScope?: CanvasScope,
      signal?: AbortSignal,
      options?: { preserveView?: boolean; canvasTone?: CanvasToneId; canvasWorkId?: string | null; taskId?: string; temporary?: boolean; getMode?: () => QueryMode },
    ) => {
      const temporary = options?.temporary;
      signal?.throwIfAborted();
      // Receive the task ID even if the caller leaves during creation.
      const started = temporary
        ? await bff.startFreechat(source.id, query, model, branchFrom?.parentContext ?? null, undefined, true)
        : options?.taskId
          ? await bff.startFreechat(source.id, query, model, branchFrom?.parentContext ?? null, undefined, undefined, options.taskId)
          : await bff.startFreechat(source.id, query, model, branchFrom?.parentContext ?? null);
      if (signal?.aborted) {
        await bff.cleanup(started.task_id);
        return;
      }
      dispatch({
        type: "CONVERSATION_STARTED",
        id: started.task_id,
        provisionalId: options?.taskId,
        source: started.source,
        database: started.database,
        databases: started.databases,
        title: query,
        createdAt: Date.now(),
        mode: options?.getMode?.() ?? mode,
        canvasWorkId: options?.canvasWorkId ?? null,
        parentThreadId: branchFrom?.parentThreadId ?? null,
        parentNodeId: branchFrom?.parentNodeId ?? null,
        canvasTone: options?.canvasTone,
        canvasScope,
        preserveView: options?.preserveView,
        temporary,
      });
      sendMessage(started.task_id, query, model);
      if (temporary) return;
      // Fire-and-forget: a short AI title for the sidebar (from the first query).
      bff
        .summaryTitle(query, model)
        .then((r) => {
          if (r.title) dispatch({ type: "SET_SUMMARY", id: started.task_id, summary: r.title });
        })
        .catch(() => {}); // best-effort; sidebar falls back to the raw query
    },
    [dispatch, sendMessage],
  );

  const startLocalBranch = useCallback(
    (
      source: DataSource | undefined,
      database: string,
      databases: string[],
      query: string,
      branchFrom: { parentThreadId: string; parentNodeId: string },
      canvasScope?: CanvasScope,
      canvasTone?: CanvasToneId,
      canvasWorkId?: string | null,
    ) => {
      const id =
        typeof crypto !== "undefined" && "randomUUID" in crypto
          ? `local_${crypto.randomUUID()}`
          : `local_${Date.now()}_${Math.random().toString(36).slice(2)}`;
      dispatch({
        type: "LOCAL_BRANCH_STARTED",
        id,
        source,
        database,
        databases,
        title: query,
        createdAt: Date.now(),
        canvasWorkId,
        parentThreadId: branchFrom.parentThreadId,
        parentNodeId: branchFrom.parentNodeId,
        canvasTone,
        canvasScope,
      });
      return id;
    },
    [dispatch],
  );

  const answerLocalBranch = useCallback(
    async (id: string, query: string, parentContext: string, model?: string | null) => {
      try {
        const response = await bff.branchAnswer(query, parentContext, model);
        dispatch({ type: "LOCAL_BRANCH_ANSWERED", id, answer: response.answer });
      } catch (e) {
        dispatch({ type: "CONV_ERROR", id, message: errorMessage(e) });
      }
    },
    [dispatch],
  );

  /** Stop the in-flight agent turn. Optimistically flips the conversation to a
   *  terminal "stopped" state; the still-open turn() POST resolves shortly after
   *  the backend aborts the loop. */
  const cancel = useCallback(
    (taskId: string) => {
      dispatch({ type: "TURN_STOPPED", id: taskId });
      const stream = streams.current.get(taskId);
      if (!stream?.handle) return;
      const turn = stream.turn;
      const closeIfCurrent = () => {
        if (streams.current.get(taskId) === stream && stream.turn === turn) unsubscribe(taskId);
      };
      // Keep the stream for the cancellation's done event so its index is
      // recorded before a subsequent turn reopens the conversation.
      bff.cancel(taskId)
        .then(({ status }) => {
          if (status === "no_active_turn") closeIfCurrent();
        })
        .catch((error) => {
          closeIfCurrent();
          console.error("cancel failed", error);
        });
    },
    [dispatch, unsubscribe],
  );

  const answerPending = useCallback(
    (taskId: string, answer: string) => {
      return bff
        .answerUser(taskId, answer)
        .then(() => bff.session(taskId))
        .then((snapshot) => dispatch({ type: "SYNC_SESSION_STATE", id: taskId, state: snapshot.state }))
        .catch((e) => dispatch({ type: "CONV_ERROR", id: taskId, message: errorMessage(e) }));
    },
    [dispatch],
  );

  /** The user's answer to a write the agent is waiting on. The card disables at once. */
  const answerWrite = useCallback(
    async (taskId: string, writeId: string, decision: "apply" | "discard") => {
      dispatch({ type: "WRITE_ANSWERED", id: taskId, writeId, status: decision === "apply" ? "applied" : "discarded" });
      try {
        await bff.confirmWrite(taskId, writeId, decision);
        if (decision === "apply") sourcesChangedRef.current?.();
      } catch (error) {
        const status = httpStatus(error);
        const message = error instanceof Error ? error.message : String(error);
        // 404: nothing is waiting any more (e.g. the backend restarted), so the write is gone.
        if (status === 404) dispatch({ type: "WRITE_ANSWERED", id: taskId, writeId, status: "discarded" });
        // 409 "already ...": decided elsewhere; the next event or sync settles the real state.
        else if (status === 409 && /already/i.test(message)) return;
        // 409 otherwise: approved, but the data changed since the preview, so nothing was applied.
        else if (status === 409) {
          dispatch({ type: "WRITE_ANSWERED", id: taskId, writeId, status: "discarded", reason: "conflict" });
          throw error;
        } else {
          dispatch({ type: "WRITE_ANSWERED", id: taskId, writeId, status: "pending" });
          throw error;
        }
      }
    },
    [dispatch],
  );

  /** Conversations whose Revert button is planning right now (a double click or held R plans once). */
  const planningReverts = useRef(new Set<string>());

  /** Plan reverting a turn's applied writes from its Revert button. */
  const revertTurn = useCallback(
    async (taskId: string, turn: number) => {
      const conv = getConversation?.(taskId);
      if (!conv?.source || isLivePlan(conv.pendingRevert) || planningReverts.current.has(taskId)) return;
      const writeIds = revertStateForTurn(conv, turn).writeIds;
      if (writeIds.length === 0) return;
      planningReverts.current.add(taskId);
      try {
        const plan = await bff.revert(conv.source.id, writeIds);
        dispatch({ type: "REVERT_PLANNED", id: taskId, plan: { ...plan, sourceId: conv.source.id, startedByButton: true } });
      } finally {
        planningReverts.current.delete(taskId);
      }
    },
    [dispatch, getConversation],
  );

  /** The user's answer to a revert plan, from the agent's request or from the Revert button. */
  const answerRevert = useCallback(
    async (taskId: string, revertId: string, decision: "revert" | "cancel") => {
      const conv = getConversation?.(taskId);
      const plan = conv?.pendingRevert?.revertId === revertId ? conv.pendingRevert : null;
      const sourceId = plan?.sourceId || conv?.source?.id;
      if (!sourceId) return;
      const planIds = plan?.writes.map((w) => w.writeId) ?? [];
      dispatch(decision === "cancel"
        ? { type: "REVERT_SETTLED", id: taskId, sourceId, writeIds: [], reverted: false }
        : { type: "REVERT_ANSWERING", id: taskId, answering: true });
      try {
        const result = await bff.confirmRevert(sourceId, revertId, decision);
        if (decision === "revert" && result.status === "reverted") {
          const writeIds = result.writeIds.length ? result.writeIds : planIds;
          const outcome = conv ? revertOutcome(conv, plan, revertId, writeIds, result.restoredRows) : undefined;
          dispatch({ type: "REVERT_SETTLED", id: taskId, sourceId, writeIds, reverted: true, outcome });
          sourcesChangedRef.current?.();
        }
      } catch (error) {
        const status = httpStatus(error);
        const message = error instanceof Error ? error.message : String(error);
        if (status === 404) dispatch({ type: "REVERT_SETTLED", id: taskId, sourceId, writeIds: [], reverted: false });
        // Already running or decided: the first request (or the write_reverted event) settles it.
        else if (status === 409 && /already/i.test(message)) return;
        else if (status === 409) dispatch({ type: "REVERT_FAILED", id: taskId, message });
        else {
          dispatch({ type: "REVERT_ANSWERING", id: taskId, answering: false });
          throw error;
        }
      }
    },
    [dispatch, getConversation],
  );

  /** Rebuild a reloaded conversation's write cards from the backend's log (writable sources only). */
  const syncWrites = useCallback(
    async (taskId: string) => {
      const source = getConversation?.(taskId)?.source;
      // Demo sources are writable too; the backend answers [] when a source is not writable.
      if (!source || (source.source_type !== "test_write" && source.source_type !== "demo")) return;
      try {
        const { writes } = await bff.listWrites(taskId, source.id);
        dispatch({ type: "WRITES_SYNCED", id: taskId, writes });
      } catch {
        // Best-effort: write events and the next open retry the sync.
      }
    },
    [dispatch, getConversation],
  );

  const deleteConversation = useCallback(
    async (taskId: string) => {
      streams.current.get(taskId)?.handle?.close();
      streams.current.delete(taskId);
      dispatch({ type: "DELETE_CONVERSATION", id: taskId });
      try {
        await bff.cleanup(taskId);
      } catch {
        // Best-effort cleanup only: the user asked to remove local history first.
      }
    },
    [dispatch],
  );

  const clearConversations = useCallback((taskIds: string[]) => {
    taskIds.forEach((taskId) => {
      streams.current.get(taskId)?.handle?.close();
      streams.current.delete(taskId);
      bff.cleanup(taskId).catch(() => {
        // Local history is cleared immediately; backend cleanup is best effort.
      });
    });
  }, []);

  return {
    startConversation,
    startLocalBranch,
    answerLocalBranch,
    sendMessage,
    answerPending,
    answerWrite,
    revertTurn,
    answerRevert,
    syncWrites,
    cancel,
    subscribe,
    deleteConversation,
    clearConversations,
  };
}
