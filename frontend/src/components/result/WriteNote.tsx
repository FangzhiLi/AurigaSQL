import type { ReactNode } from "react";
import { Pencil, Undo } from "lucide-react";
import { cn } from "../../lib/cn";
import { roundChangeText, type RoundChange } from "../../lib/writeState";

/** A muted one-line note above a round's result (a refused write, or the agent's own explanation). */
export function WriteNote({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  return <p className="mb-1 whitespace-pre-wrap text-[12px] leading-relaxed text-faint">{text}</p>;
}

/** A round's body: the result parts show unless `hide` is set (a note-only round). */
export function WriteNoteGate({ hide, children }: { hide: boolean; children: ReactNode }) {
  return hide ? null : <>{children}</>;
}

/** Chip at the top of a round that changed data: "Changed data · 3 rows in orders" in the accent
 *  tint, or "Reverted · 3 rows restored" in grey once its changes were reverted. */
export function RoundChangeChip({ change, className }: { change: RoundChange | null | undefined; className?: string }) {
  if (!change) return null;
  const reverted = change.state === "reverted";
  const Icon = reverted ? Undo : Pencil;
  return (
    <span
      className={cn(
        "inline-flex w-fit max-w-full items-center gap-1 truncate rounded-full border bg-card px-2.5 py-0.5 text-[11.5px] font-medium",
        reverted ? "border-dashed border-faint text-muted" : "border-accent/60 text-accent",
        className,
      )}
    >
      <Icon className="h-3 w-3 shrink-0" />
      {roundChangeText(change)}
    </span>
  );
}

/** Dims a result (chat) when its turn was reverted; the round's chip says so. */
export function RevertedResult({ reverted, children }: { reverted: boolean; children: ReactNode }) {
  if (!reverted) return <>{children}</>;
  return <div className="opacity-60">{children}</div>;
}
