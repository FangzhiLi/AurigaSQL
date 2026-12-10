import { account, type AccountUser } from "../api/account";
import { setRequestUser } from "../api/requestUser";
import { CANVAS_LAYOUT_STORAGE_KEY, setCanvasLayoutStorage } from "../lib/canvasLayoutStore";
import { normalizeState, savedState, type AppStorage } from "./persistence";
import { createWorkspaceSync, type SyncTrouble } from "./workspaceSync";

export type Session = {
  user: AccountUser;
  admin: boolean;
  adminAvailable: boolean;
  storage: AppStorage;
  signOut: () => Promise<void>;
};

function createdAt(chat: unknown): number {
  const value = (chat as { createdAt?: unknown } | null)?.createdAt;
  return typeof value === "number" ? value : 0;
}

/** Who this browser is signed in as on a shared server, with their chats loaded; null when no one is. */
export async function openSession(onTrouble: (trouble: SyncTrouble | null) => void): Promise<Session | null> {
  setRequestUser(null);
  const me = await account.me();
  if (!me.user) return null;
  setRequestUser(me.user.id); // so these are this person's chats, or an error
  const workspace = await account.workspace();
  const loaded = normalizeState({
    ...(workspace.state.app as object | undefined),
    conversations: [...workspace.chats].sort((a, b) => createdAt(b) - createdAt(a)),
  });

  const sync = createWorkspaceSync({ ...account, onTrouble }, loaded);
  let layout = JSON.stringify(workspace.state.canvas_layout ?? {});
  setCanvasLayoutStorage({
    getItem: (key) => (key === CANVAS_LAYOUT_STORAGE_KEY ? layout : null),
    setItem: (key, value) => {
      if (key !== CANVAS_LAYOUT_STORAGE_KEY || value === layout) return;
      layout = value;
      sync.saveCanvasLayout(JSON.parse(value) as object);
    },
  });

  const flushWhenHidden = () => {
    if (document.visibilityState === "hidden") void sync.flush();
  };
  document.addEventListener("visibilitychange", flushWhenHidden);

  let left = false;
  // A reload leaves nothing of this person behind in the page: no chats, open sockets or timers.
  const leave = () => {
    if (left) return;
    left = true;
    sync.stop();
    document.removeEventListener("visibilitychange", flushWhenHidden);
    window.location.reload();
  };
  setRequestUser(me.user.id, leave);

  return {
    user: me.user,
    admin: me.admin,
    adminAvailable: me.adminAvailable,
    storage: {
      load: () => loaded,
      save: (state, temporaryMode) =>
        sync.save(savedState(state, temporaryMode), new Set(state.conversations.map((conversation) => conversation.id))),
    },
    signOut: async () => {
      await sync.flush();
      await account.logout();
      leave();
    },
  };
}
