import { afterEach, describe, expect, it, vi } from "vitest";
import { HISTORY_AVATAR_ASSET_COUNTS } from "../components/home/HistoryAvatar";
import { reducer } from "../state/reducer";
import { loadAppState, saveAppState } from "../state/persistence";
import { initialState, type AppState } from "../state/types";
import { HISTORY_AVATAR_COUNTS, historyAvatarIndex } from "./historyAvatar";

function submit(state: AppState, id: string, createdAt: number) {
  return reducer(state, { type: "CHAT_SUBMITTED", id, title: id, createdAt });
}

describe("History avatar assignment", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("keeps collection sizes in sync with the drawings", () => {
    expect(HISTORY_AVATAR_COUNTS).toEqual(HISTORY_AVATAR_ASSET_COUNTS);
  });

  it("avoids the three recent works in every icon set, including overlapping pending submissions", () => {
    let state = initialState;
    for (let i = 0; i < 200; i += 1) {
      const recent = state.conversations.slice(0, 3);
      state = submit(state, `question-${i}`, i);
      for (const count of Object.values(HISTORY_AVATAR_COUNTS)) {
        expect(recent.map((chat) => chat.historyAvatar! % count))
          .not.toContain(state.conversations[0].historyAvatar! % count);
      }
    }
  });

  it("keeps assignments when confirming out of order, even if a legacy server changes the ID", () => {
    let state = submit(initialState, "first", 1);
    const firstAvatar = state.conversations[0].historyAvatar;
    state = submit(state, "second", 2);
    const secondAvatar = state.conversations[0].historyAvatar;
    state = reducer(state, {
      type: "CONVERSATION_STARTED", id: "server-first", provisionalId: "first", title: "first",
      database: "db", databases: ["db"], mode: "agent", createdAt: 3,
    });
    expect(state.conversations.map((chat) => chat.historyAvatar)).toEqual([secondAvatar, firstAvatar]);
  });

  it("preserves legacy avatars and avoids them when assigning a new work", () => {
    const old = submit(initialState, "legacy", 1).conversations[0];
    delete old.historyAvatar;
    const state = submit({ ...initialState, conversations: [old] }, "new", 2);
    expect(state.conversations[1].historyAvatar).toBeUndefined();
    for (const count of Object.values(HISTORY_AVATAR_COUNTS)) {
      expect(state.conversations[0].historyAvatar! % count).not.toBe(historyAvatarIndex("legacy", count));
    }
  });

  it("inherits the work's avatar for Canvas branches and independent roots sharing the work", () => {
    const root = submit(initialState, "root", 1);
    const branch = reducer(root, {
      type: "LOCAL_BRANCH_STARTED", id: "branch", title: "branch", parentThreadId: "root", parentNodeId: "n0",
      database: "db", databases: ["db"], createdAt: 2,
    });
    const sameWork = reducer(branch, {
      type: "CONVERSATION_STARTED", id: "other-root", title: "root", canvasWorkId: "root", mode: "workspace",
      database: "db", databases: ["db"], createdAt: 3,
    });
    expect(new Set(sameWork.conversations.map((chat) => chat.historyAvatar)).size).toBe(1);
  });

  it("persists assignments across refresh and ignores invalid stored values", () => {
    const data = new Map<string, string>();
    vi.stubGlobal("window", { localStorage: {
      getItem: (key: string) => data.get(key) ?? null,
      setItem: (key: string, value: string) => data.set(key, value),
      removeItem: (key: string) => data.delete(key),
    } });
    const state = reducer(submit(initialState, "root", 1), {
      type: "CONVERSATION_STARTED", id: "root", provisionalId: "root", title: "root", mode: "agent",
      database: "db", databases: ["db"], createdAt: 2,
    });
    saveAppState(state);
    expect(loadAppState().conversations[0].historyAvatar).toBe(state.conversations[0].historyAvatar);
    for (const invalid of [-1, 1.5, "2", Number.MAX_SAFE_INTEGER + 1]) {
      saveAppState({ ...state, conversations: [{ ...state.conversations[0], historyAvatar: invalid as number }] });
      expect(loadAppState().conversations[0].historyAvatar).toBeUndefined();
    }
  });
});
