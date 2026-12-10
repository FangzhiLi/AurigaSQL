import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import App from "./App";
import { SHARED_SERVER } from "./api/client";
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

  if (stage.name === "ready") return <App key={stage.session.user.id} storage={stage.session.storage} />;
  if (stage.name === "loading") return null;
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-4 p-6 text-center">
      <p>{stage.name === "failed" ? stage.message : "Sign in to use AurigaSQL."}</p>
      {stage.name === "failed" && (
        <button type="button" onClick={open} className="cursor-pointer underline">
          Try again
        </button>
      )}
    </main>
  );
}

/** On a shared server people sign in and their chats live there. Otherwise the app runs as it always has. */
export default function Root() {
  return SHARED_SERVER ? <SharedApp /> : <App />;
}
