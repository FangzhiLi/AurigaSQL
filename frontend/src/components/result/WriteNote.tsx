import type { ReactNode } from "react";
import { cn } from "../../lib/cn";
import { roundChangeText, roundTagLabel, type RoundChange } from "../../lib/writeState";

/** A muted one-line note above a round's result (a refused write, or the agent's own explanation). */
export function WriteNote({ text }: { text: string | null | undefined }) {
  if (!text) return null;
  return <p className="mb-1 whitespace-pre-wrap text-[12px] leading-relaxed text-faint">{text}</p>;
}

/** A round's body: the result parts show unless `hide` is set (a note-only round). */
export function WriteNoteGate({ hide, children }: { hide: boolean; children: ReactNode }) {
  return hide ? null : <>{children}</>;
}

/** Small tag on a result: what the round did ("Deleted 182 rows") in the accent colour, "Reverted" in grey. */
export function RoundTag({ change, className }: { change: RoundChange | null | undefined; className?: string }) {
  if (!change) return null;
  const reverted = change.state === "reverted";
  return (
    <span
      title={roundChangeText(change)}
      className={cn(
        "shrink-0 rounded-full border bg-card px-2 py-px text-[10.5px] font-medium",
        reverted ? "border-line text-muted" : "border-accent/50 text-accent",
        className,
      )}
    >
      {roundTagLabel(change)}
    </span>
  );
}

// The frame's padding and border push the round in; the avatar beside it keeps its distance from the frame.
const FRAME_AVATAR_GAP = "[--avatar-gap:25px]";

/** A chat round that changed data sits in a tinted frame; once reverted the frame turns grey and
 *  striped with a dashed edge, the round dims and a "Reverted" tag sits at its top right. A round
 *  that changed nothing renders as before. */
export function RoundFrame({ change, children }: { change: RoundChange | null | undefined; children: ReactNode }) {
  if (!change) return <div className="flex flex-col gap-3">{children}</div>;
  if (change.state === "changed") {
    return <div className={cn("flex flex-col gap-3 rounded-2xl border border-accent/30 bg-accent-soft/40 p-3", FRAME_AVATAR_GAP)}>{children}</div>;
  }
  return (
    <div className={cn("reverted-stripes flex flex-col gap-2 rounded-2xl border border-dashed border-faint p-3", FRAME_AVATAR_GAP)}>
      <div className="flex justify-end">
        <RoundTag change={change} />
      </div>
      <div className="flex flex-col gap-3 opacity-60">{children}</div>
    </div>
  );
}
