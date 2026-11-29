import { afterEach, describe, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { HistoryAvatar, HISTORY_AVATAR_ASSET_COUNTS } from "../components/home/HistoryAvatar";
import { reducer } from "../state/reducer";
import { loadAppState, saveAppState } from "../state/persistence";
import { initialState, type AppState } from "../state/types";
import { HISTORY_AVATAR_COUNTS, historyAvatarHue, historyAvatarIndex, normalizeHistoryAvatars } from "./historyAvatar";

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
        const pairs = state.conversations.map((chat) => `${chat.historyAvatar! % count}:${chat.historyAvatarVariant}`);
        expect(new Set(pairs).size).toBe(state.conversations.length);
      }
    }
  });

  it("uses every pet shape before repeating, then distinguishes repeated shapes with fixed colours", () => {
    let state = initialState;
    for (let i = 0; i < 12; i += 1) state = submit(state, `question-${i}`, i);
    expect(new Set(state.conversations.map((chat) => chat.historyAvatar! % 12)).size).toBe(12);
    state = submit(state, "thirteenth", 13);
    expect(state.conversations[0].historyAvatarVariant).toBeGreaterThan(0);
    const angles = Array.from({ length: 1000 }, (_, index) => historyAvatarHue(index));
    expect(new Set(angles).size).toBe(angles.length);
    expect(angles.every((angle) => Math.abs(angle) < 36)).toBe(true);
  });

  it("renders different stable palettes for repeated shapes in every set, including monochrome sketches", () => {
    for (const set of Object.keys(HISTORY_AVATAR_COUNTS) as Array<keyof typeof HISTORY_AVATAR_COUNTS>) {
      const render = (variant: number) => renderToStaticMarkup(createElement(HistoryAvatar, { seed: "same", set, index: 0, variant }));
      expect(render(0)).not.toContain("style=");
      const variants = Array.from({ length: 20 }, (_, index) => render(index));
      expect(new Set(variants).size).toBe(variants.length);
      expect(render(1)).toBe(render(1));
      expect(render(1)).toContain(set === "starSketch" ? "color:hsl(" : "filter:hue-rotate(");
    }
  });

  it("migrates repeated legacy icons once, keeps work branches together, and is stable on later loads", () => {
    const root = submit(initialState, "root", 1).conversations[0];
    const old = Array.from({ length: 30 }, (_, index) => ({
      ...root, id: `old-${index}`, createdAt: index, historyAvatar: 0, historyAvatarVariant: undefined,
    }));
    const branch = { ...old[0], id: "branch", parentThreadId: old[0].id, createdAt: 31 };
    const migrated = normalizeHistoryAvatars([...old, branch]);
    for (const count of Object.values(HISTORY_AVATAR_COUNTS)) {
      expect(new Set(migrated.slice(0, 30).map((chat) => `${chat.historyAvatar! % count}:${chat.historyAvatarVariant}`)).size).toBe(30);
    }
    expect(migrated.at(-1)?.historyAvatar).toBe(migrated[0].historyAvatar);
    expect(migrated.at(-1)?.historyAvatarVariant).toBe(migrated[0].historyAvatarVariant);
    expect(normalizeHistoryAvatars(migrated)).toEqual(migrated);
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

  it("persists assignments across refresh and repairs invalid stored values", () => {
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
      expect(Number.isSafeInteger(loadAppState().conversations[0].historyAvatar)).toBe(true);
      expect(loadAppState().conversations[0].historyAvatar!).toBeGreaterThanOrEqual(0);
    }
  });
});
