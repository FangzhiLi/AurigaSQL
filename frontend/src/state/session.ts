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
  /** Saves what is left and signs out. When something can't be saved it resolves to false, still
   *  signed in; `discard` signs out all the same. */
  signOut: (discard?: boolean) => Promise<boolean>;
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

  const sync = createWorkspaceSync({ ...account, onTrouble }, loaded, workspace.layouts);
  let layouts = JSON.stringify(workspace.layouts);
  setCanvasLayoutStorage({
    getItem: (key) => (key === CANVAS_LAYOUT_STORAGE_KEY ? layouts : null),
    setItem: (key, value) => {
      if (key !== CANVAS_LAYOUT_STORAGE_KEY || value === layouts) return;
      layouts = value;
      sync.saveCanvasLayouts(JSON.parse(value) as Record<string, object>);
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
    signOut: async (discard = false) => {
      if (!discard && !(await sync.flush())) return false;
      await account.logout();
      leave();
      return true;
    },
  };
}
