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
