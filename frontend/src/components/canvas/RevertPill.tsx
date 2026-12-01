import { RotateCcw } from "lucide-react";
import { cn } from "../../lib/cn";
import { revertTooltip, type RevertButtonState } from "../../lib/writeState";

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
        "nodrag nopan flex items-center gap-2 border border-line bg-card/95 font-semibold text-ink shadow-[0_14px_34px_rgba(15,23,42,0.12)] transition",
        enabled ? "hover:bg-card" : "cursor-not-allowed opacity-50",
        compact ? "rounded-[13px] px-2.5 py-1 text-[11px]" : "rounded-[15px] px-3 py-1.5 text-[13px]",
      )}
      aria-label="Revert this change"
    >
      <RotateCcw className={compact ? "h-3 w-3" : "h-3.5 w-3.5"} />
      Revert
      <span className="text-muted">R</span>
    </button>
  );
}
