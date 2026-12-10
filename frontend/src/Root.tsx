import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import App from "./App";
import { account } from "./api/account";
import { SHARED_SERVER } from "./api/client";
import { LoginPage, ServerProblem } from "./components/account/LoginPage";
import { LoginScene } from "./components/account/LoginScene";
import { AccountContext, type Account } from "./state/accountContext";
import { openSession, type Session } from "./state/session";
import type { SyncTrouble } from "./state/workspaceSync";

const SYNC_TOAST = "workspace-sync";

function showTrouble(trouble: SyncTrouble | null) {
  if (trouble === null) toast.dismiss(SYNC_TOAST);
  else if (trouble.kind === "refused") toast.error(trouble.message);
  else toast.warning("Changes aren't saved yet. Retrying…", { id: SYNC_TOAST, duration: Infinity });
}

function SignedInApp({ session }: { session: Session }) {
  const [user, setUser] = useState(session.user);
  const [admin, setAdmin] = useState(session.admin);
  const value = useMemo<Account>(() => ({
    user,
    admin,
    adminAvailable: session.adminAvailable,
    rename: async (name) => setUser(await account.rename(name)),
    unlockAdmin: async (code) => {
      await account.unlockAdmin(code);
      setAdmin(true);
    },
    signOut: session.signOut,
  }), [admin, session, user]);
  return (
    <AccountContext.Provider value={value}>
      <App storage={session.storage} />
    </AccountContext.Provider>
  );
}

function SharedApp() {
  const [session, setSession] = useState<Session | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);
  /** The login page is up. Someone already signed in never sees it; for anyone else it stays until
   *  its glass has opened over their chats. */
  const [atLogin, setAtLogin] = useState(false);
  const open = useCallback(() => {
    setOpening(true);
    openSession(showTrouble).then(
      (session) => {
        if (session) {
          setSession(session);
          return;
        }
        setProblem(null);
        setAtLogin(true);
      },
      (error: unknown) => {
        setProblem(error instanceof Error ? error.message : String(error));
        setAtLogin(true);
      },
    ).finally(() => setOpening(false));
  }, []);
  // Once per page, also in StrictMode: a second session would save alongside the first.
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current) return;
    opened.current = true;
    open();
  }, [open]);

  return (
    <>
      {session && <SignedInApp session={session} />}
      {atLogin && (
        <LoginScene leaving={session !== null} onGone={() => setAtLogin(false)}>
          {problem === null
            ? <LoginPage opening={opening} onSignedIn={open} />
            : <ServerProblem message={problem} busy={opening} onRetry={open} />}
        </LoginScene>
      )}
    </>
  );
}

/** On a shared server people sign in and their chats live there. Otherwise the app runs as it always has. */
export default function Root() {
  return SHARED_SERVER ? <SharedApp /> : <App />;
}
