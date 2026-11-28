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
      database: "temporary-database", databases: ["temporary-database"], createdAt: 2, temporary: true,
    });
    const completed = reducer(open, { type: "TURN_DONE", id: "temporary-id" });

    expect(completed.activeId).toBe("temporary-id");
    expect(buildHistoryItems(completed.conversations).map((item) => item.primary.id)).toEqual(["saved-id"]);
    expect(collectNotices(new Map([["temporary-id", "starting"]]), completed.conversations, () => false, true)).toEqual([]);

    saveAppState(completed);
    const serialized = db.get("aurigasql.app-state.v1")!;
    expect(serialized).not.toMatch(/temporary-id|Temporary question|temporary-database/);
    expect(loadAppState().conversations.map((conversation) => conversation.id)).toEqual(["saved-id"]);

    const exited = reducer(completed, { type: "DELETE_CONVERSATION", id: "temporary-id" });
    expect(exited).toMatchObject({
      view: "home", activeId: null, canvasDb: saved.canvasDb,
      currentCanvasWorkId: saved.currentCanvasWorkId, conversations: saved.conversations,
    });
  });
});
