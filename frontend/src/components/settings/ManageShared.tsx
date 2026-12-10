import { useState, type FormEvent } from "react";
import { useAccount } from "../../state/accountContext";

/** "Manage" beside the shared models: asks for the admin code, which lasts for this login. Shows
 *  nothing when the server has no code, or it has been entered. */
export function ManageShared({ onUnlocked }: { onUnlocked: () => void }) {
  const account = useAccount();
  const [asking, setAsking] = useState(false);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!account || account.admin || !account.adminAvailable) return null;

  function close() {
    setAsking(false);
    setCode("");
    setError("");
  }

  async function unlock(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await account!.unlockAdmin(code);
      close();
      onUnlocked();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  if (!asking) {
    return (
      <button type="button" onClick={() => setAsking(true)} className="rounded-md px-1.5 py-0.5 text-[12px] font-medium text-accent transition hover:bg-hover">
        Manage
      </button>
    );
  }
  return (
    <form onSubmit={unlock} className="mt-2 w-full rounded-2xl border border-line bg-surface p-3">
      <label htmlFor="admin-code" className="text-[12.5px] font-medium text-muted">Admin code</label>
      <div className="mt-1.5 flex gap-2">
        <input
          id="admin-code"
          type="password"
          autoFocus
          autoComplete="off"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          className="h-9 min-w-0 flex-1 rounded-xl border border-line bg-card px-3 text-[14px] text-ink outline-none focus:border-accent"
        />
        <button type="button" onClick={close} className="h-9 rounded-xl px-3 text-[13px] text-muted transition hover:bg-hover hover:text-ink">Cancel</button>
        <button type="submit" disabled={busy || !code} className="h-9 rounded-xl bg-invert px-3.5 text-[13px] font-medium text-invert-ink transition hover:opacity-90 disabled:opacity-45">Unlock</button>
      </div>
      {error && <p role="alert" className="mt-2 text-[12px] text-danger">{error}</p>}
    </form>
  );
}
