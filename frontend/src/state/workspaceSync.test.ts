import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { initialState, type AppState, type Conversation } from "./types";
import { createWorkspaceSync } from "./workspaceSync";

function chat(id: string, patch: Partial<Conversation> = {}): Conversation {
  return {
    id, database: "shop", databases: ["shop"], mode: "agent", canvasWorkId: null, parentThreadId: null,
    parentNodeId: null, title: id, summary: null, rawEvents: [], timeline: [], pendingQuestion: null, status: "done",
    turnInFlight: false, sseConnected: false, error: null, createdAt: 1, writes: {}, pendingRevert: null, ...patch,
  };
}
const withChats = (...conversations: Conversation[]): AppState => ({ ...initialState, conversations });
const httpError = (status: number, message = "no") => Object.assign(new Error(message), { status });

function setup(loaded: AppState = initialState, layouts: Record<string, object> = {}) {
  const api = {
    putChat: vi.fn<(id: string, body: object) => Promise<unknown>>(async () => {}),
    deleteChat: vi.fn<(id: string) => Promise<unknown>>(async () => {}),
    putLayout: vi.fn<(id: string, body: object) => Promise<unknown>>(async () => {}),
    deleteLayout: vi.fn<(id: string) => Promise<unknown>>(async () => {}),
    putState: vi.fn(async () => {}),
    onTrouble: vi.fn(),
  };
  const sync = createWorkspaceSync({ ...api, delayMs: 100 }, loaded, layouts);
  const save = (state: AppState, all = state) => sync.save(state, new Set(all.conversations.map((c) => c.id)));
  return { ...api, sync, save };
}

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

describe("createWorkspaceSync", () => {
  it("sends only the chats that changed, and not what the server already has", async () => {
    const [a, b] = [chat("a"), chat("b")];
    const t = setup(withChats(a, b));
    t.save(withChats(a, b));
    t.save(withChats(a, { ...b, title: "renamed" }));
    await vi.advanceTimersByTimeAsync(100);
    expect(t.putChat).toHaveBeenCalledTimes(1);
    expect(t.putChat).toHaveBeenCalledWith("b", expect.objectContaining({ title: "renamed" }));
    expect(t.putState).not.toHaveBeenCalled();
  });

  it("ignores changes to parts that aren't saved, so an old tab can't overwrite a newer copy", async () => {
    const a = chat("a");
    const t = setup(withChats(a));
    t.save(withChats({ ...a, sseConnected: true, writes: {}, timeline: [], pendingRevert: null }));
    await vi.advanceTimersByTimeAsync(1000);
    expect(t.putChat).not.toHaveBeenCalled();
  });

  it("leaves the rebuilt parts out of what it sends", async () => {
    const t = setup();
    t.save(withChats(chat("a")));
    await t.sync.flush();
    const body = t.putChat.mock.calls[0]![1];
    expect(body).toHaveProperty("rawEvents");
    for (const key of ["timeline", "writes", "writeRejections", "pendingRevert"]) expect(body).not.toHaveProperty(key);
  });

  it("sends a chat that keeps changing once per delay, with the latest content", async () => {
    const t = setup();
    for (let i = 0; i < 5; i += 1) t.save(withChats(chat("a", { title: `v${i}` })));
    await vi.advanceTimersByTimeAsync(100);
    expect(t.putChat).toHaveBeenCalledTimes(1);
    expect(t.putChat.mock.calls[0]![1]).toMatchObject({ title: "v4" });
  });

  it("deletes a chat whose save is still queued, without saving it", async () => {
    const a = chat("a");
    const t = setup(withChats(a));
    t.save(withChats({ ...a, title: "changed" }));
    t.save(withChats());
    await vi.advanceTimersByTimeAsync(1000);
    expect(t.putChat).not.toHaveBeenCalled();
    expect(t.deleteChat).toHaveBeenCalledExactlyOnceWith("a");
  });

  it("deletes a chat only after a save already on its way has finished", async () => {
    const t = setup();
    let finish = () => {};
    t.putChat.mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve; }));
    t.save(withChats(chat("a")));
    await vi.advanceTimersByTimeAsync(100);
    t.save(withChats());
    await vi.advanceTimersByTimeAsync(1000);
    expect(t.deleteChat).not.toHaveBeenCalled();
    finish();
    await vi.advanceTimersByTimeAsync(100);
    expect(t.deleteChat).toHaveBeenCalledExactlyOnceWith("a");
  });

  it("does not delete a chat that is only left out of saving", async () => {
    const a = chat("a");
    const t = setup(withChats(a));
    t.save(withChats(), withChats(a));
    await vi.advanceTimersByTimeAsync(1000);
    expect(t.deleteChat).not.toHaveBeenCalled();
  });

  it("retries after a failure, says so once, and clears it when everything is saved", async () => {
    const t = setup();
    t.putChat.mockRejectedValueOnce(new Error("offline")).mockRejectedValueOnce(httpError(502));
    t.save(withChats(chat("a")));
    await vi.advanceTimersByTimeAsync(5000);
    expect(t.putChat).toHaveBeenCalledTimes(3);
    expect(t.onTrouble.mock.calls).toEqual([[{ kind: "retrying" }], [null]]);
  });

  it("retries with the newest content, not the copy that failed", async () => {
    const t = setup();
    let fail = (_: Error) => {};
    t.putChat.mockImplementationOnce(() => new Promise((_, reject) => { fail = reject; }));
    t.save(withChats(chat("a", { title: "old" })));
    await vi.advanceTimersByTimeAsync(100);
    t.save(withChats(chat("a", { title: "new" })));
    fail(new Error("offline"));
    await vi.advanceTimersByTimeAsync(1000);
    expect(t.putChat).toHaveBeenCalledTimes(2);
    expect(t.putChat.mock.calls[1]![1]).toMatchObject({ title: "new" });
  });

  it("gives up on a chat the server refuses, telling the user once, and keeps saving the others", async () => {
    const t = setup();
    t.putChat.mockImplementation(async (id) => {
      if (id === "big") throw httpError(413, "This chat is too large to save.");
    });
    t.save(withChats(chat("big")));
    await vi.advanceTimersByTimeAsync(1000);
    t.save(withChats(chat("big", { title: "bigger" }), chat("b")));
    await vi.advanceTimersByTimeAsync(1000);
    expect(t.putChat.mock.calls.map(([id]) => id)).toEqual(["big", "b"]);
    expect(t.onTrouble.mock.calls).toEqual([[{ kind: "refused", message: "This chat is too large to save." }]]);
  });

  it("sends nothing more once stopped", async () => {
    const t = setup();
    t.save(withChats(chat("a")));
    t.sync.stop();
    t.save(withChats(chat("b")));
    await t.sync.flush();
    await vi.advanceTimersByTimeAsync(1000);
    expect(t.putChat).not.toHaveBeenCalled();
  });

  it("saves the view settings on their own", async () => {
    const t = setup();
    t.save({ ...initialState, sidebar_width: 333 });
    await t.sync.flush();
    expect(t.putState.mock.calls).toEqual([[expect.objectContaining({ sidebar_width: 333 })]]);
  });

  it("sends only the canvas layouts that changed or went away", async () => {
    const t = setup(initialState, { same: { x: 1, y: 2 }, moved: { x: 1 }, gone: { x: 1 } });
    t.sync.saveCanvasLayouts({ same: { y: 2, x: 1 }, moved: { x: 5 }, fresh: { x: 3 } });
    await t.sync.flush();
    expect(t.putLayout.mock.calls).toEqual([["moved", { x: 5 }], ["fresh", { x: 3 }]]);
    expect(t.deleteLayout.mock.calls).toEqual([["gone"]]);
  });

  it("says whether a flush left something unsaved", async () => {
    const t = setup();
    const a = chat("a");
    expect(await t.sync.flush()).toBe(true);
    t.putChat.mockRejectedValueOnce(new Error("offline"));
    t.save(withChats(a));
    expect(await t.sync.flush()).toBe(false);
    expect(await t.sync.flush()).toBe(true);
    t.putChat.mockRejectedValueOnce(httpError(413));
    t.save(withChats(a, chat("big")));
    expect(await t.sync.flush()).toBe(false);
    t.save(withChats(a));
    expect(await t.sync.flush()).toBe(true);
  });
});
