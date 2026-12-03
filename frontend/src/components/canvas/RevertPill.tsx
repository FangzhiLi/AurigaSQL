import type { ReactNode } from "react";
import { Undo } from "lucide-react";
import { cn } from "../../lib/cn";
import { revertTooltip, type RevertButtonState } from "../../lib/writeState";

/** Shared look of the action pills under a selected card: one line, ~26px tall (22px compact). */
export function pillClass(compact?: boolean): string {
  return cn(
    "nodrag nopan flex shrink-0 items-center gap-1.5 whitespace-nowrap border border-line bg-card/95 font-semibold text-ink shadow-[0_14px_34px_rgba(15,23,42,0.12)] transition",
    compact ? "rounded-[11px] px-2 py-[3px] text-[11px] leading-[14px]" : "rounded-[13px] px-2.5 py-1 text-[12px] leading-4",
  );
}

/** Style of the pill row: its vertical centre sits in the middle of the gap below the card. */
export function pillRowStyle(gap: number): { top: string; transform: string } {
  return { top: `calc(100% + ${gap / 2}px)`, transform: "translateY(-50%)" };
}

/** The row holding the pills. The connector line runs through the card's centre (left: 50%): with
 *  both pills, Follow Up ends half a spacing left of it and Revert starts half a spacing right of it,
 *  so the line passes through the middle between them; a lone Follow Up is centred on it. */
export function ActionPillRow({
  gap, compact, primary, secondary,
}: { gap: number; compact?: boolean; primary: ReactNode; secondary?: ReactNode }) {
  const half = compact ? 3 : 4; // half the spacing between the pills (6px compact, 8px)
  const item = "absolute top-0 flex h-full w-max items-center whitespace-nowrap";
  return (
    <div
      className={cn("absolute left-1/2 z-20 w-0", compact ? "h-[22px]" : "h-[26px]")}
      style={pillRowStyle(gap)}
    >
      <div className={item} style={{ transform: secondary ? `translateX(calc(-100% - ${half}px))` : "translateX(-50%)" }}>
        {primary}
      </div>
      {secondary && <div className={item} style={{ transform: `translateX(${half}px)` }}>{secondary}</div>}
    </div>
  );
}

/** "Revert R" pill under a selected card, styled like the Follow Up pill. */
export function RevertPill({
  status,
  onRevert,
  compact,
  sourceName,
}: {
  sourceName?: string;
  status: RevertButtonState["status"];
  onRevert: () => void;
  compact?: boolean;
}) {
  const enabled = status === "available";
  return (
    <button
      type="button"
      title={revertTooltip(status, sourceName)}
      disabled={!enabled}
      aria-disabled={!enabled}
      onClick={(e) => {
        e.stopPropagation();
        if (enabled) onRevert();
      }}
      className={cn(
        pillClass(compact),
        enabled ? "hover:bg-card" : "cursor-not-allowed opacity-50",
      )}
      aria-label="Revert this change"
    >
      <Undo className={cn("shrink-0", compact ? "h-3 w-3" : "h-3.5 w-3.5")} />
      Revert
      <span className="text-muted">R</span>
    </button>
  );
}
