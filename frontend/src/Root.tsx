import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import App from "./App";
import { account } from "./api/account";
import { SHARED_SERVER } from "./api/client";
import { LoginPage, ServerProblem } from "./components/account/LoginPage";
import { AccountContext, type Account } from "./state/accountContext";
import { openSession, type Session } from "./state/session";
import type { SyncTrouble } from "./state/workspaceSync";

const SYNC_TOAST = "workspace-sync";

function showTrouble(trouble: SyncTrouble | null) {
  if (trouble === null) toast.dismiss(SYNC_TOAST);
  else if (trouble.kind === "refused") toast.error(trouble.message);
  else toast.warning("Changes aren't saved yet. Retrying…", { id: SYNC_TOAST, duration: Infinity });
}

type Stage =
  | { name: "loading" }
  | { name: "signed_out" }
  | { name: "failed"; message: string }
  | { name: "ready"; session: Session };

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
  const [stage, setStage] = useState<Stage>({ name: "loading" });
  const open = useCallback(() => {
    setStage({ name: "loading" });
    openSession(showTrouble).then(
      (session) => setStage(session ? { name: "ready", session } : { name: "signed_out" }),
      (error: unknown) => setStage({ name: "failed", message: error instanceof Error ? error.message : String(error) }),
    );
  }, []);
  // Once per page, also in StrictMode: a second session would save alongside the first.
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current) return;
    opened.current = true;
    open();
  }, [open]);

  if (stage.name === "ready") return <SignedInApp session={stage.session} />;
  if (stage.name === "signed_out") return <LoginPage onSignedIn={open} />;
  if (stage.name === "failed") return <ServerProblem message={stage.message} onRetry={open} />;
  return null;
}

/** On a shared server people sign in and their chats live there. Otherwise the app runs as it always has. */
export default function Root() {
  return SHARED_SERVER ? <SharedApp /> : <App />;
}
