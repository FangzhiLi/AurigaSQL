import { useState, type FormEvent, type ReactNode } from "react";
import { account } from "../../api/account";

const PRIMARY = "flex min-h-11 w-full items-center justify-center rounded-xl bg-accent px-4 py-2 text-[15px] font-semibold text-accent-ink transition hover:opacity-90 disabled:opacity-50";
const SECONDARY = "flex min-h-11 w-full items-center justify-center rounded-xl border border-line bg-card px-4 py-2 text-[15px] font-medium text-ink transition hover:bg-hover disabled:opacity-50";

/** Reads the new question out, and keeps a second press of Enter from answering it. */
function focusHeading(heading: HTMLHeadingElement | null) {
  heading?.focus();
}

/** The brand over one centered card, for signing in and for when the server can't be reached. */
export function LoginShell({ children }: { children: ReactNode }) {
  return (
    <main className="login-page flex min-h-full flex-col items-center justify-center gap-7 px-5 py-12 text-ink">
      <p className="text-[28px] font-semibold tracking-tight">
        <span className="text-accent">Auriga</span>SQL
      </p>
      <div className="w-full max-w-[400px] rounded-[20px] border border-line bg-card px-8 pb-7 pt-9 shadow-[0_12px_32px_rgba(0,0,0,0.06)]">
        {children}
      </div>
    </main>
  );
}

export function ServerProblem({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <LoginShell>
      <p role="alert" className="mb-5 text-[14px] leading-normal text-muted">{message}</p>
      <button type="button" onClick={onRetry} className={PRIMARY}>Try again</button>
    </LoginShell>
  );
}

export function LoginPage({ onSignedIn }: { onSignedIn: () => void }) {
  const [name, setName] = useState("");
  /** The saved spelling of a name someone already uses, once the server has said so. */
  const [knownName, setKnownName] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function signIn(value: string, existingOk: boolean) {
    setBusy(true);
    setError("");
    try {
      const taken = await account.login(value, existingOk);
      if (taken === null) {
        onSignedIn(); // stays busy: the page is about to change
        return;
      }
      setKnownName(taken);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
    setBusy(false);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (name.trim() && !busy) void signIn(name, false);
  }

  return (
    <LoginShell>
      {knownName === null ? (
        <form onSubmit={submit} className="flex flex-col gap-5">
          <div className="flex flex-col gap-1.5">
            <h1 className="text-[24px] font-semibold tracking-tight">Welcome</h1>
            <p className="text-[14px] leading-normal text-muted">Tell us your name to get started. No password needed.</p>
          </div>
          <div className="flex flex-col gap-2">
            <label htmlFor="login-name" className="text-[13px] font-medium">Your name</label>
            <input
              id="login-name"
              autoFocus
              value={name}
              maxLength={40}
              autoComplete="name"
              placeholder="e.g. Alex Chen"
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? "login-error" : undefined}
              onChange={(event) => setName(event.target.value)}
              className="h-11 w-full rounded-xl border border-line bg-card px-3.5 text-[15px] text-ink placeholder:text-faint focus:border-accent focus:outline-none focus:ring-[3px] focus:ring-accent-soft"
            />
            {error && <p id="login-error" role="alert" className="text-[13px] leading-snug text-danger">{error}</p>}
          </div>
          <button type="submit" disabled={busy || !name.trim()} className={PRIMARY}>Continue</button>
          <p className="text-center text-[12px] leading-normal text-muted">You can change your name any time.</p>
        </form>
      ) : (
        <div className="flex flex-col gap-5">
          <div className="flex flex-col gap-1.5">
            <h1 ref={focusHeading} tabIndex={-1} className="text-[24px] font-semibold tracking-tight outline-none">Welcome back?</h1>
            <p className="text-[14px] leading-normal text-muted [overflow-wrap:anywhere]">
              <span className="font-medium text-ink">{knownName}</span> has been here before. Is that you?
            </p>
          </div>
          {error && <p role="alert" className="text-[13px] leading-snug text-danger">{error}</p>}
          <div className="flex flex-col gap-2.5">
            <button type="button" disabled={busy} onClick={() => void signIn(knownName, true)} className={PRIMARY}>
              <span className="min-w-0 truncate">Continue as {knownName}</span>
            </button>
            <button type="button" disabled={busy} onClick={() => { setKnownName(null); setError(""); }} className={SECONDARY}>
              Use another name
            </button>
          </div>
        </div>
      )}
    </LoginShell>
  );
}
