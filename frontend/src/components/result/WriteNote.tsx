import type { ReactNode } from "react";

/** A muted one-line note above a round's result (a refused write, or the agent's own explanation). */
export function WriteNote({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  return <p className="mb-1 whitespace-pre-wrap text-[12px] leading-relaxed text-faint">{text}</p>;
}

/** A round's body: the result parts show unless `hide` is set (a note-only round). */
export function WriteNoteGate({ hide, children }: { hide: boolean; children: ReactNode }) {
  return hide ? null : <>{children}</>;
}

/** Small tag marking a result whose changes were reverted. */
export function RevertedTag({ className }: { className?: string }) {
  return (
    <span className={`shrink-0 rounded-full border border-line bg-card px-2 py-px text-[10.5px] font-medium text-muted ${className ?? ""}`}>
      Reverted
    </span>
  );
}

/** Dims a result (chat) and tags it "Reverted" at its top-right when its turn was reverted. */
export function RevertedResult({ reverted, children }: { reverted: boolean; children: ReactNode }) {
  if (!reverted) return <>{children}</>;
  return (
    <div className="relative opacity-60">
      {children}
      <RevertedTag className="absolute right-2 top-2" />
    </div>
  );
}
