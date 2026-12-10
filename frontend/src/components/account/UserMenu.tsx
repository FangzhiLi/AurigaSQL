import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { ArrowLeftRight, ChevronsUpDown, LogOut, Pencil, Settings2 } from "lucide-react";
import { cn } from "../../lib/cn";
import { useAccount } from "../../state/accountContext";
import { useOpenSettings } from "../../state/settingsContext";
import { UserAvatar } from "./UserAvatar";

const ITEM = "flex h-9 w-full items-center gap-2.5 rounded-[9px] px-2.5 text-left text-[14px] text-ink transition-colors hover:bg-hover focus-visible:bg-hover focus-visible:outline-none disabled:opacity-50";

type View = "menu" | "name" | "unsaved";

/** The signed-in person, opening a menu with the name, settings, switching user and signing out. "row"
 *  shows the name and opens upward (sidebar); "avatar" is the avatar alone and opens to the right. */
export function UserMenu({ variant, className }: { variant: "row" | "avatar"; className?: string }) {
  const account = useAccount();
  const openSettings = useOpenSettings();
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<View>("menu");
  /** The view the menu was just reached from: focus goes to the item that led there. */
  const [backFrom, setBackFrom] = useState<View | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const nameId = useId();

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      setOpen(false);
      buttonRef.current?.focus();
    };
    window.addEventListener("pointerdown", onPointerDown, true);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("pointerdown", onPointerDown, true);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  if (!account) return null;
  const { user } = account;

  function toggle() {
    setView("menu");
    setBackFrom(null);
    setError("");
    setOpen((value) => !value);
  }

  function backToMenu() {
    setBackFrom(view);
    setView("menu");
    setError("");
  }

  function signOut(discard: boolean) {
    void run(async () => {
      if (!(await account!.signOut(discard))) setView("unsaved");
    });
  }

  async function run(action: () => Promise<void>, after?: () => void) {
    setBusy(true);
    setError("");
    try {
      await action();
      after?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  function saveName(event: FormEvent) {
    event.preventDefault();
    void run(() => account!.rename(name), () => {
      setOpen(false);
      buttonRef.current?.focus();
    });
  }

  return (
    <div ref={rootRef} className={cn("relative min-w-0", className)}>
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={variant === "avatar" ? user.name : undefined}
        title={user.name}
        onClick={toggle}
        className={cn(
          "transition-colors",
          variant === "row"
            ? cn("flex w-full min-w-0 items-center gap-2.5 rounded-xl px-2 py-1.5 text-left hover:bg-hover", open && "bg-hover")
            : "flex h-full w-full items-center justify-center rounded-full hover:opacity-85",
        )}
      >
        <UserAvatar user={user} size={variant === "row" ? "sm" : "md"} />
        {variant === "row" && (
          <>
            <span className="min-w-0 flex-1 truncate text-[14px] text-ink">{user.name}</span>
            <ChevronsUpDown className="h-3.5 w-3.5 shrink-0 text-faint" />
          </>
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Your account"
          className={cn(
            "absolute z-40 rounded-[14px] border border-line bg-card p-1.5 text-left shadow-[0_12px_28px_var(--shadow)]",
            variant === "row" ? "bottom-[calc(100%+12px)] left-0 w-full min-w-[220px]" : "bottom-0 left-[calc(100%+12px)] w-60",
          )}
        >
          <div className="mb-1 flex items-center gap-2.5 border-b border-line px-2.5 pb-3 pt-2">
            <UserAvatar user={user} size="lg" />
            <span className="min-w-0 truncate text-[14px] font-semibold text-ink" title={user.name}>{user.name}</span>
          </div>
          {view === "name" ? (
            <form onSubmit={saveName} className="flex flex-col gap-2 px-2.5 pb-2 pt-1.5">
              <label htmlFor={nameId} className="text-[12px] font-medium text-muted">Your name</label>
              <input
                id={nameId}
                autoFocus
                value={name}
                maxLength={40}
                autoComplete="off"
                onChange={(event) => setName(event.target.value)}
                onFocus={(event) => event.target.select()}
                className="h-9 w-full rounded-[10px] border border-line bg-card px-2.5 text-[14px] text-ink focus:border-accent focus:outline-none"
              />
              <div className="flex justify-end gap-1.5">
                <button type="button" onClick={backToMenu} className="h-8 rounded-[9px] px-3 text-[13px] text-muted hover:bg-hover hover:text-ink">
                  Cancel
                </button>
                <button type="submit" disabled={busy || !name.trim()} className="h-8 rounded-[9px] bg-accent px-3 text-[13px] font-medium text-accent-ink hover:opacity-90 disabled:opacity-50">
                  Save
                </button>
              </div>
            </form>
          ) : view === "unsaved" ? (
            <div role="alert" className="flex flex-col gap-3 px-2.5 pb-2 pt-1.5">
              <p className="text-[13px] leading-snug text-ink">
                Some changes aren&apos;t saved yet. If you sign out now, they will be lost.
              </p>
              <div className="flex flex-col gap-1">
                <button type="button" disabled={busy} onClick={() => signOut(true)} className="h-8 rounded-[9px] border border-danger/25 text-[13px] font-medium text-danger hover:bg-danger/5 disabled:opacity-50">
                  Sign out anyway
                </button>
                <button type="button" autoFocus disabled={busy} onClick={backToMenu} className="h-8 rounded-[9px] text-[13px] text-muted hover:bg-hover hover:text-ink">
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <>
              <button type="button" className={ITEM} disabled={busy} autoFocus={backFrom === "name"} onClick={() => { setName(user.name); setView("name"); }}>
                <Pencil className="h-4 w-4 text-muted" />
                Edit name
              </button>
              {openSettings && (
                <button
                  type="button"
                  className={ITEM}
                  disabled={busy}
                  onClick={() => {
                    setOpen(false);
                    buttonRef.current?.focus();
                    openSettings();
                  }}
                >
                  <Settings2 className="h-4 w-4 text-muted" />
                  Settings
                </button>
              )}
              <button type="button" className={ITEM} disabled={busy} onClick={() => signOut(false)}>
                <ArrowLeftRight className="h-4 w-4 text-muted" />
                Switch user
              </button>
              <button type="button" className={ITEM} disabled={busy} autoFocus={backFrom === "unsaved"} onClick={() => signOut(false)}>
                <LogOut className="h-4 w-4 text-muted" />
                Sign out
              </button>
            </>
          )}
          {error && <p role="alert" className="px-2.5 pb-1.5 pt-1 text-[12px] leading-snug text-danger">{error}</p>}
        </div>
      )}
    </div>
  );
}
