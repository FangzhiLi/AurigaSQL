import type { TimelineEvent, RawAgentEvent } from "../lib/buildTimeline";
import type { StreamEvent } from "../api/eventStream";
import type { DataSource } from "../api/bff";
import type { CanvasToneId } from "../lib/canvasTones";
import { DEFAULT_SIDEBAR_WIDTH } from "../lib/sidebarWidth";
import type { HistoryAvatarShapes } from "../lib/historyAvatar";

export type ConversationStatus =
  | "starting"
  | "active"
  | "waiting_user"
  | "done"
  | "stopped"
  | "error";
export type QueryMode = "agent" | "workspace";

export type SourceMismatch = {
  selectedSource: DataSource;
  suggestedSource: DataSource;
};

export type WriteRow = { before: Record<string, unknown> | null; after: Record<string, unknown> | null };
export type WriteSummary = {
  writeId: string;
  turn: number;
  table: string;
  kind: "insert" | "update" | "delete";
  rowCount: number;
  rows: WriteRow[];
  status: "pending" | "applied" | "discarded" | "reverted" | "reset";
  pk?: string[]; // the table's primary key columns (rows are keyed by these)
  reason?: string; // why a discarded write was not applied ("conflict", "declined", ...)
};
export type WriteRejectionCategory =
  | "already_matches" | "no_rows" | "unsupported" | "unsafe_table" | "too_many_rows" | "read_only";
export type WriteRejection = { category: WriteRejectionCategory; rows: number | null; limit: number | null };
export type BlockedRow = {
  table: string;
  key: Record<string, unknown>;
  expected: Record<string, unknown> | null;
  current: Record<string, unknown> | null;
  foundByWrite: string | null;
};
export type RevertPlan = {
  revertId: string;
  sourceId: string;
  status: "ok" | "cascade" | "blocked";
  targetIds: string[]; // the writes the user asked to revert; the rest of `writes` are later ones that must go first
  writes: { writeId: string; threadLabel: string; table: string; kind: string; rows: WriteRow[]; pk?: string[] }[];
  reason: string;
  startedByButton: boolean;
  blockedRows: BlockedRow[]; // rows changed outside AurigaSQL (blocked plans)
  sql: string[]; // the statements the revert runs or would have run
  answering: boolean; // the user's answer is in flight
  error?: string; // the server's reason a confirmed revert did not run
};

/** A revert that went through: its card collapses into "Reverted · restored {n} rows". */
export type RevertOutcome = {
  revertId: string;
  turn: number; // the round its card was shown in
  writeIds: string[];
  restoredRows: number;
  startedByButton: boolean; // chat shows the "Revert this change" bubble before the line
};

export type Conversation = {
  id: string; // backend task_id
  historyAvatar?: number; // legacy/default shape index; per-collection assignments take precedence
  historyAvatarVariant?: number; // fixed palette variation, unique with its shape across saved works
  historyAvatarShapes?: HistoryAvatarShapes; // independent saved shape for each collection size
  temporary?: boolean;
  provisional?: boolean;
  sourceMismatch?: SourceMismatch;
  source?: DataSource;
  database: string;
  databases: string[];
  mode: QueryMode; // creation mode; the active view controls how history is displayed
  canvasWorkId: string | null; // groups all runs/cards that belong to one canvas work/session
  parentThreadId: string | null; // branch threads: which conversation they follow up from
  parentNodeId: string | null; // branch threads: which card inside the parent thread they follow up from
  canvasTone?: CanvasToneId;
  title: string; // the user's first query, verbatim — never truncate here (echo dedupe + root node depend on it)
  summary: string | null; // short AI-generated title for the sidebar (falls back to title)
  rawEvents: RawAgentEvent[];
  timeline: TimelineEvent[];
  pendingQuestion: string | null;
  status: ConversationStatus;
  turnInFlight: boolean;
  sseConnected: boolean;
  error: string | null;
  createdAt: number;
  writes: Record<string, WriteSummary>; // database writes the agent proposed, by write id
  pendingRevert: RevertPlan | null; // a revert plan waiting for the user's confirmation
  writeRejections?: Record<number, WriteRejection>; // latest refused write per turn (absent in conversations saved before)
  revertOutcomes?: RevertOutcome[]; // reverts that went through (absent in conversations saved before)
};

export type View = "home" | "workspace_setup" | "result" | "canvas";
export type CanvasScope = "all" | "active";

export type AppState = {
  sidebar_width: number;
  view: View;
  conversations: Conversation[]; // newest first — this IS the History list
  activeId: string | null;
  canvasDb: string | null;      // canvas-level database (first thread's choice; per-root pickers are a future UI change)
  currentCanvasWorkId: string | null; // active canvas work/session; Start over creates a new one
  canvasScope: CanvasScope;
  answerTarget: string | null;  // which conversation the composer's answer goes to (click a question node to switch)
  entryMode: QueryMode;
};

export const initialState: AppState = {
  sidebar_width: DEFAULT_SIDEBAR_WIDTH,
  view: "home",
  conversations: [],
  activeId: null,
  canvasDb: null,
  currentCanvasWorkId: null,
  canvasScope: "all",
  answerTarget: null,
  entryMode: "agent",
};

export type Action =
  | { type: "SET_SIDEBAR_WIDTH"; width: number }
  | { type: "CHAT_SUBMITTED"; id: string; title: string; createdAt: number }
  | { type: "CHAT_SOURCE_SELECTED"; id: string; source: DataSource }
  | { type: "CHAT_SOURCE_MISMATCH"; id: string; mismatch: SourceMismatch }
  | { type: "CHAT_START_DISCARDED"; id: string }
  | {
      type: "CONVERSATION_STARTED";
      id: string;
      source?: DataSource;
      database: string;
      databases: string[];
      title: string;
      createdAt: number;
      mode: QueryMode;
      canvasWorkId?: string | null;
      parentThreadId?: string | null;
      parentNodeId?: string | null;
      canvasTone?: CanvasToneId;
      canvasScope?: CanvasScope;
      preserveView?: boolean;
      temporary?: boolean;
      provisionalId?: string;
    }
  | {
      type: "LOCAL_BRANCH_STARTED";
      id: string;
      source?: DataSource;
      database: string;
      databases: string[];
      title: string;
      createdAt: number;
      canvasWorkId?: string | null;
      parentThreadId: string;
      parentNodeId: string;
      canvasTone?: CanvasToneId;
      canvasScope?: CanvasScope;
    }
  | {
      type: "LOCAL_BRANCH_ANSWERED";
      id: string;
      answer: string;
    }
  | { type: "SSE_EVENT"; id: string; event: StreamEvent; eventIndex?: number }
  | { type: "WRITES_SYNCED"; id: string; writes: WriteSummary[] }
  | { type: "WRITE_ANSWERED"; id: string; writeId: string; status: WriteSummary["status"]; reason?: string }
  | { type: "REVERT_PLANNED"; id: string; plan: RevertPlan }
  | { type: "REVERT_ANSWERING"; id: string; answering: boolean }
  | { type: "REVERT_FAILED"; id: string; message: string }
  | { type: "DISMISS_REVERT"; id: string }
  | {
      type: "REVERT_SETTLED";
      id: string;
      sourceId: string; // write ids are unique per source: every conversation on it gets the reverted status
      writeIds: string[];
      reverted: boolean;
      outcome?: RevertOutcome;
    }
  | { type: "SOURCE_RESET"; sourceId: string; writeIds: string[] } // the source went back to the original data
  | { type: "SYNC_AGENT_EVENTS"; id: string; events: RawAgentEvent[] }
  | { type: "SYNC_SESSION_STATE"; id: string; state: Record<string, unknown> }
  | { type: "SSE_STATUS"; id: string; connected: boolean }
  | { type: "TURN_SENT"; id: string }
  | { type: "TURN_DONE"; id: string }
  | { type: "TURN_STOPPED"; id: string }
  | { type: "SET_SUMMARY"; id: string; summary: string }
  | { type: "ANSWER_SENT"; id: string }
  | { type: "CONV_ERROR"; id: string; message: string }
  | { type: "SESSION_NOT_FOUND"; id: string; message: string }
  | { type: "DELETE_CONVERSATION"; id: string }
  | { type: "NEW_FLOW" }
  | { type: "START_OVER_WORKSPACE"; view?: "home" | "canvas"; canvasWorkId?: string | null }
  | { type: "OPEN_CONVERSATION"; id: string; view?: "result" | "canvas" }
  | { type: "OPEN_WORKSPACE_SETUP" }
  | { type: "OPEN_WORKSPACE"; database: string; preserveActiveThread?: boolean }
  | { type: "SET_VIEW"; view: View; canvasScope?: CanvasScope }
  | { type: "SET_ANSWER_TARGET"; id: string | null }
  | { type: "SET_ENTRY_MODE"; mode: QueryMode };
