import type { ReactNode } from "react";
import { RotateCcw } from "lucide-react";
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
  return { top: `calc(100% + ${gap / 2}px)`, transform: "translate(-50%, -50%)" };
}

/** The row holding the pills: sized to its content (w-max) so centring ignores the card width. */
export function ActionPillRow({ gap, compact, children }: { gap: number; compact?: boolean; children: ReactNode }) {
  return (
    <div
      className={cn("absolute left-1/2 z-20 flex w-max items-center whitespace-nowrap", compact ? "gap-1.5" : "gap-2")}
      style={pillRowStyle(gap)}
    >
      {children}
    </div>
  );
}

/** "Revert R" pill under a selected card, styled like the Follow Up pill. */
export function RevertPill({
  status,
  onRevert,
  compact,
}: {
  status: RevertButtonState["status"];
  onRevert: () => void;
  compact?: boolean;
}) {
  const enabled = status === "available";
  return (
    <button
      type="button"
      title={revertTooltip(status)}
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
      <RotateCcw className={cn("shrink-0", compact ? "h-3 w-3" : "h-3.5 w-3.5")} />
      Revert
      <span className="text-muted">R</span>
    </button>
  );
}
