import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { loadCanvasLayout, pruneCanvasLayouts, saveCanvasLayout, setCanvasLayoutStorage } from "../lib/canvasLayoutStore";
import { openSession } from "./session";

// api/client reads these when it is first imported.
vi.hoisted(() => {
  Object.assign(globalThis, { window: {} });
});

const savedChat = (id: string, createdAt: number) => ({
  id, createdAt, database: "shop", databases: ["shop"], mode: "agent", title: id, rawEvents: [], status: "done",
});

let requests: Array<{ method: string; path: string; user: string | undefined; body: unknown }>;
let answers: Record<string, { status?: number; body: unknown }>;
const reload = vi.fn();

beforeEach(() => {
  requests = [];
  reload.mockClear();
  answers = {
    "/auth/me": { body: { multi_user: true, user: { id: "u1", name: "Ana" }, admin: false, admin_available: true } },
    "/workspace": { body: { chats: [savedChat("old", 1), savedChat("new", 2)], layouts: {}, state: { app: { sidebar_width: 320 } } } },
  };
  vi.stubGlobal("document", {
    visibilityState: "visible", querySelector: () => null, addEventListener: vi.fn(), removeEventListener: vi.fn(),
  });
  vi.stubGlobal("window", { location: { reload }, setTimeout, clearTimeout });
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const path = new URL(url).pathname;
    requests.push({
      path, method: init.method ?? "GET", user: (init.headers as Record<string, string>)["X-AurigaSQL-User"],
      body: typeof init.body === "string" ? JSON.parse(init.body) : undefined,
    });
    const answer = answers[path] ?? { body: { status: "ok" } };
    return new Response(JSON.stringify(answer.body), { status: answer.status ?? 200 });
  }));
});
afterEach(() => {
  setCanvasLayoutStorage(null);
  vi.unstubAllGlobals();
});

describe("openSession", () => {
  it("is null when nobody is signed in, without asking for chats", async () => {
    answers["/auth/me"] = { body: { multi_user: true, user: null, admin: false, admin_available: false } };
    expect(await openSession(vi.fn())).toBeNull();
    expect(requests.map((request) => request.path)).toEqual(["/auth/me"]);
  });

  it("loads the person's chats, newest first, and names them in later requests", async () => {
    const session = await openSession(vi.fn());
    const state = session!.storage.load();
    expect(state.conversations.map((conversation) => conversation.id)).toEqual(["new", "old"]);
    expect(state.sidebar_width).toBe(320);
    expect(requests[1]).toMatchObject({ path: "/workspace", user: "u1" });
  });

  it("keeps canvas layouts on the server", async () => {
    const session = await openSession(vi.fn());
    saveCanvasLayout("work", { anchors: { a: { cx: 1, top: 2 } }, expanded: [] });
    expect(loadCanvasLayout("work").anchors).toEqual({ a: { cx: 1, top: 2 } });
    await session!.signOut();
    expect(requests.find((request) => request.path === "/workspace/layouts/work")?.body).toHaveProperty("anchors");
  });

  it("sends only the canvas that changed, so an old tab can't undo another tab's layouts", async () => {
    const layout = { anchors: { t: { cx: 1, top: 2 } }, expanded: [], touchedAt: 5, viewport: { x: 0, y: 0, zoom: 1 } };
    answers["/workspace"]!.body = { ...(answers["/workspace"]!.body as object), layouts: { mine: layout, other: layout } };
    const session = await openSession(vi.fn());
    saveCanvasLayout("mine", { anchors: { t: { cx: 9, top: 9 } }, expanded: [] });
    pruneCanvasLayouts(new Set(["t"]));
    await session!.signOut();
    expect(requests.slice(2).map((request) => `${request.method} ${request.path}`))
      .toEqual(["PUT /workspace/layouts/mine", "POST /auth/logout"]);
  });

  it("stays signed in while something can't be saved, unless told to sign out anyway", async () => {
    const session = await openSession(vi.fn());
    const state = session!.storage.load();
    answers["/workspace/chats/new"] = { status: 502, body: { detail: "down" } };
    session!.storage.save({ ...state, conversations: state.conversations.slice(1) }, false);
    expect(await session!.signOut()).toBe(false);
    expect(requests.map((request) => request.path)).not.toContain("/auth/logout");
    expect(reload).not.toHaveBeenCalled();
    expect(await session!.signOut(true)).toBe(true);
    expect(requests.at(-1)?.path).toBe("/auth/logout");
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("saves what is left before signing out, then reloads the page", async () => {
    const session = await openSession(vi.fn());
    const state = session!.storage.load();
    session!.storage.save({ ...state, conversations: state.conversations.slice(1) }, false);
    await session!.signOut();
    expect(requests.slice(2).map((request) => `${request.method} ${request.path}`))
      .toEqual(["DELETE /workspace/chats/new", "POST /auth/logout"]);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("reloads and drops unsent changes once the server says this person is signed out", async () => {
    const session = await openSession(vi.fn());
    const state = session!.storage.load();
    answers["/workspace/chats/new"] = { status: 401, body: { detail: "Sign in" } };
    session!.storage.save({ ...state, conversations: state.conversations.slice(1) }, false);
    await session!.signOut().catch(() => {});
    expect(reload).toHaveBeenCalledTimes(1);
    const count = requests.length;
    session!.storage.save({ ...state, conversations: [] }, false);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(requests).toHaveLength(count);
  });

  it("does not reload when loading the chats fails", async () => {
    answers["/workspace"] = { status: 401, body: { detail: "Sign in" } };
    await expect(openSession(vi.fn())).rejects.toThrow("Sign in");
    expect(reload).not.toHaveBeenCalled();
  });
});
