import { afterEach, describe, expect, it, vi } from "vitest";
import { buildHistoryItems } from "../lib/conversationHistory";
import { loadAppState, saveAppState } from "./persistence";
import { reducer } from "./reducer";
import { initialState } from "./types";
import { collectNotices } from "./useCompletionNotifications";

describe("temporary chat", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("keeps temporary messages and session metadata out of history, storage, and notifications", () => {
    const db = new Map<string, string>();
    vi.stubGlobal("window", {
      localStorage: {
        getItem: (key: string) => db.get(key) ?? null,
        setItem: (key: string, value: string) => db.set(key, value),
        removeItem: (key: string) => db.delete(key),
      },
    });
    const saved = reducer(initialState, {
      type: "CONVERSATION_STARTED", id: "saved-id", title: "Saved question", mode: "agent",
      database: "saved-database", databases: ["saved-database"], createdAt: 1,
    });
    const open = reducer(saved, {
      type: "CONVERSATION_STARTED", id: "temporary-id", title: "Temporary question", mode: "agent",
      database: "temporary-database", databases: ["temporary-database"], createdAt: 2,
      temporary: true, canvasWorkId: "temporary-work",
    });
    const completed = reducer(open, { type: "TURN_DONE", id: "temporary-id" });

    expect(completed.activeId).toBe("temporary-id");
    expect(buildHistoryItems(completed.conversations).map((item) => item.primary.id)).toEqual(["saved-id"]);
    expect(collectNotices(new Map([["temporary-id", "starting"]]), completed.conversations, () => false, true)).toEqual([]);

    const canvas = reducer(completed, { type: "SET_VIEW", view: "canvas" });
    const fork = reducer(canvas, {
      type: "CONVERSATION_STARTED", id: "temporary-fork", title: "Temporary fork", mode: "workspace",
      database: "temporary-database", databases: ["temporary-database"], createdAt: 3,
      temporary: true, canvasWorkId: "temporary-work", parentThreadId: "temporary-id",
    });
    expect(fork).toMatchObject({
      view: "canvas", activeId: "temporary-fork", canvasDb: saved.canvasDb,
      currentCanvasWorkId: saved.currentCanvasWorkId,
    });
    expect(fork.conversations.filter((conversation) => conversation.temporary)
      .map((conversation) => conversation.canvasWorkId)).toEqual(["temporary-work", "temporary-work"]);
    const backToChat = reducer(fork, { type: "OPEN_CONVERSATION", id: "temporary-id", view: "result" });
    expect(backToChat).toMatchObject({ view: "result", activeId: "temporary-id" });

    saveAppState(fork, true);
    const serialized = db.get("aurigasql.app-state.v1")!;
    expect(serialized).not.toMatch(/temporary-id|Temporary question|temporary-database|temporary-work|temporary-fork/);
    expect(loadAppState().conversations.map((conversation) => conversation.id)).toEqual(["saved-id"]);

    const exited = reducer(completed, { type: "DELETE_CONVERSATION", id: "temporary-id" });
    expect(exited).toMatchObject({
      view: "home", activeId: null, canvasDb: saved.canvasDb,
      currentCanvasWorkId: saved.currentCanvasWorkId, conversations: saved.conversations,
    });
  });

  it("keeps settled revert outcomes across a reload and loads conversations saved without them", () => {
    const db = new Map<string, string>();
    vi.stubGlobal("window", {
      localStorage: {
        getItem: (key: string) => db.get(key) ?? null,
        setItem: (key: string, value: string) => db.set(key, value),
        removeItem: (key: string) => db.delete(key),
      },
    });
    let state = reducer(initialState, {
      type: "CONVERSATION_STARTED", id: "a", title: "Q", mode: "agent", database: "d", databases: ["d"], createdAt: 1,
    });
    state = reducer(state, {
      type: "CONVERSATION_STARTED", id: "b", title: "Q2", mode: "agent", database: "d", databases: ["d"], createdAt: 2,
    });
    const outcome = { revertId: "R1", turn: 0, writeIds: ["W1"], restoredRows: 3, startedByButton: true };
    state = reducer(state, { type: "REVERT_SETTLED", id: "a", sourceId: "", writeIds: ["W1"], reverted: true, outcome });
    saveAppState(state);
    const saved = JSON.parse(db.get("aurigasql.app-state.v1")!);
    delete saved.conversations.find((c: { id: string }) => c.id === "b").revertOutcomes;
    saved.conversations.find((c: { id: string }) => c.id === "a").revertOutcomes.push({ revertId: 5 });
    db.set("aurigasql.app-state.v1", JSON.stringify(saved));
    const loaded = loadAppState().conversations;
    expect(loaded.find((c) => c.id === "a")!.revertOutcomes).toEqual([outcome]);
    expect(loaded.find((c) => c.id === "b")!.revertOutcomes).toEqual([]);
  });
});
