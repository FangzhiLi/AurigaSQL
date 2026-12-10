import { expectArray, expectBoolean, expectRecord, expectString, jsonFetch } from "./client";

export type AccountUser = { id: string; name: string };
export type Me = { user: AccountUser | null; admin: boolean; adminAvailable: boolean };
export type Workspace = { chats: unknown[]; layouts: Record<string, unknown>; state: Record<string, unknown> };

const SAVE_TIMEOUT_MS = 30_000;
/** Browsers finish a "keepalive" request after the page closes, but only up to 64 KB of them. */
const KEEPALIVE_CHARS = 15_000;

function readUser(value: unknown): AccountUser {
  const record = expectRecord(value, "user");
  return { id: expectString(record.id, "user.id"), name: expectString(record.name, "user.name") };
}

function save(path: string, body: object) {
  const keepalive = document.visibilityState === "hidden" && JSON.stringify(body).length < KEEPALIVE_CHARS;
  return jsonFetch(path, { method: "PUT", json: body, keepalive, timeoutMs: SAVE_TIMEOUT_MS });
}

function remove(path: string) {
  return jsonFetch(path, { method: "DELETE", keepalive: true, timeoutMs: SAVE_TIMEOUT_MS });
}

export const account = {
  me: () => jsonFetch<Me>("/auth/me", { timeoutMs: 15_000 }, (value) => {
    const record = expectRecord(value, "me");
    return {
      user: record.user === null ? null : readUser(record.user),
      admin: expectBoolean(record.admin, "me.admin"),
      adminAvailable: expectBoolean(record.admin_available, "me.admin_available"),
    };
  }),
  /** Null once signed in; the saved spelling of the name when it is in use and `existingOk` is false. */
  login: (name: string, existingOk: boolean) =>
    jsonFetch<string | null>("/auth/login", { json: { name, existing_ok: existingOk }, timeoutMs: 15_000 }, (value) => {
      const record = expectRecord(value, "login");
      return record.status === "exists" ? expectString(record.name, "login.name") : null;
    }),
  rename: (name: string) =>
    jsonFetch("/auth/me", { method: "PATCH", json: { name }, timeoutMs: 15_000 }, (value) => readUser(expectRecord(value, "rename").user)),
  unlockAdmin: (code: string) => jsonFetch("/auth/admin", { json: { code }, timeoutMs: 15_000 }),
  logout: () => jsonFetch("/auth/logout", { method: "POST" }),
  workspace: () => jsonFetch<Workspace>("/workspace", undefined, (value) => {
    const record = expectRecord(value, "workspace");
    return {
      chats: expectArray(record.chats, "workspace.chats", (chat) => chat),
      layouts: expectRecord(record.layouts, "workspace.layouts"),
      state: expectRecord(record.state, "workspace.state"),
    };
  }),
  putChat: (id: string, body: object) => save(`/workspace/chats/${encodeURIComponent(id)}`, body),
  deleteChat: (id: string) => remove(`/workspace/chats/${encodeURIComponent(id)}`),
  putLayout: (canvasId: string, body: object) => save(`/workspace/layouts/${encodeURIComponent(canvasId)}`, body),
  deleteLayout: (canvasId: string) => remove(`/workspace/layouts/${encodeURIComponent(canvasId)}`),
  putState: (body: object) => save("/workspace/state/app", body),
};
