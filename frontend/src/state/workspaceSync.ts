import type { AppState, Conversation } from "./types";

/** Rebuilt or fetched again when the chat opens, so not worth sending. */
const NOT_SAVED = ["timeline", "writes", "writeRejections", "pendingRevert", "sseConnected"] as const;
const SAVED_VIEW_KEYS = ["sidebar_width", "canvasDb", "currentCanvasWorkId", "canvasScope"] as const;

const MAX_RETRY_MS = 30_000;

export type WorkspaceStateKey = "app" | "canvas_layout";

/** "retrying": nothing is lost yet. "refused": the server won't take this item, so it isn't retried. */
export type SyncTrouble = { kind: "retrying" } | { kind: "refused"; message: string };

type SyncOptions = {
  putChat: (id: string, body: object) => Promise<unknown>;
  deleteChat: (id: string) => Promise<unknown>;
  putState: (key: WorkspaceStateKey, body: object) => Promise<unknown>;
  /** Called once when saving starts to fail, and with null once everything is saved again. */
  onTrouble: (trouble: SyncTrouble | null) => void;
  delayMs?: number;
};

export type WorkspaceSync = ReturnType<typeof createWorkspaceSync>;

function chatBody(conversation: Conversation): object {
  const body: Record<string, unknown> = { ...conversation };
  for (const key of NOT_SAVED) delete body[key];
  return body;
}

function viewBody(state: AppState): object {
  return Object.fromEntries(SAVED_VIEW_KEYS.map((key) => [key, state[key]]));
}

/** State is never changed in place, so comparing the values themselves is enough. A chat whose
 *  unsaved parts changed must not count: sending it could overwrite a newer copy from another tab. */
function sameBody(a: object, b: object): boolean {
  const left = a as Record<string, unknown>;
  const right = b as Record<string, unknown>;
  return [...new Set([...Object.keys(left), ...Object.keys(right)])].every((key) => Object.is(left[key], right[key]));
}

function isRefused(error: unknown): boolean {
  const status = (error as { status?: unknown } | null)?.status;
  return typeof status === "number" && status >= 400 && status < 500 && ![401, 408, 429].includes(status);
}

/** Sends what changed in the app's state to the server, at most once per `delayMs`. `loaded` is
 *  what the server already has. */
export function createWorkspaceSync(
  { putChat, deleteChat, putState, onTrouble, delayMs = 2000 }: SyncOptions,
  loaded: AppState,
) {
  const chats = new Map(loaded.conversations.map((conversation) => [conversation.id, chatBody(conversation)]));
  let view = viewBody(loaded);
  // The latest unsent job for each item; a newer one takes the place of an older one.
  const queue = new Map<string, () => Promise<unknown>>();
  // Items the server won't take (a chat over the size limit): told once, then left alone.
  const refused = new Set<string>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let sending: Promise<void> | null = null;
  let failures = 0;
  let stopped = false;

  function schedule() {
    if (stopped || sending || timer !== undefined || queue.size === 0) return;
    timer = setTimeout(() => void flush(), failures ? Math.min(delayMs * 2 ** failures, MAX_RETRY_MS) : delayMs);
  }

  function enqueue(key: string, job: () => Promise<unknown>) {
    if (stopped || refused.has(key)) return;
    queue.set(key, job);
    schedule();
  }

  async function sendQueued() {
    const batch = [...queue];
    queue.clear();
    const results = await Promise.allSettled(batch.map(([, job]) => job()));
    if (stopped) return;
    let failed = false;
    results.forEach((result, index) => {
      if (result.status === "fulfilled") return;
      const [key, job] = batch[index]!;
      if (isRefused(result.reason)) {
        refused.add(key);
        onTrouble({ kind: "refused", message: (result.reason as Error).message });
        return;
      }
      failed = true;
      if (!queue.has(key)) queue.set(key, job);
    });
    if (failed) {
      failures += 1;
      if (failures === 1) onTrouble({ kind: "retrying" });
    } else if (failures) {
      failures = 0;
      onTrouble(null);
    }
  }

  /** Sends everything queued now. Resolves once it is sent, or an attempt has failed. */
  async function flush(): Promise<void> {
    if (sending) await sending;
    clearTimeout(timer);
    timer = undefined;
    if (stopped || queue.size === 0) return;
    if (sending) return flush();
    sending = sendQueued();
    await sending;
    sending = null;
    schedule();
  }

  return {
    /** `state` as savedState() returns it; `allIds` also names the chats it leaves out. */
    save(state: AppState, allIds: ReadonlySet<string>) {
      for (const conversation of state.conversations) {
        const { id } = conversation;
        const body = chatBody(conversation);
        const sent = chats.get(id);
        if (sent && sameBody(sent, body)) continue;
        chats.set(id, body);
        enqueue(`chat:${id}`, () => putChat(id, body));
      }
      for (const id of [...chats.keys()]) {
        if (allIds.has(id)) continue;
        chats.delete(id);
        refused.delete(`chat:${id}`);
        enqueue(`chat:${id}`, () => deleteChat(id));
      }
      const nextView = viewBody(state);
      if (!sameBody(view, nextView)) {
        view = nextView;
        enqueue("state:app", () => putState("app", nextView));
      }
    },
    saveCanvasLayout(layout: object) {
      enqueue("state:canvas_layout", () => putState("canvas_layout", layout));
    },
    flush,
    /** Drops whatever is still queued, so it can't reach the next person's account. */
    stop() {
      stopped = true;
      clearTimeout(timer);
      queue.clear();
    },
  };
}
