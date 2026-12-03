import { Undo } from "lucide-react";
import { cn } from "../../lib/cn";
import { revertTooltip, type RevertButtonState } from "../../lib/writeState";
import { IconHint } from "./IconHint";

/** Chat-toolbar Revert control; always shown, enabled only when the round has writes to undo. */
export function RevertIcon({
  status,
  onRevert,
  error,
  sourceName,
}: {
  status: RevertButtonState["status"];
  onRevert: () => void;
  error?: string | null;
  sourceName?: string;
}) {
  const enabled = status === "available";
  return (
    <>
      {error && <span role="alert" className="self-center text-[12px] text-red-600">{error}</span>}
      <IconHint label={revertTooltip(status, sourceName)}>
        <button
          type="button"
          onClick={enabled ? onRevert : undefined}
          disabled={!enabled}
          aria-disabled={!enabled}
          aria-label="Revert this change"
          className={cn(
            "flex h-8 w-8 items-center justify-center rounded-lg text-muted transition-colors",
            enabled ? "hover:bg-hover hover:text-ink" : "cursor-not-allowed opacity-40",
          )}
        >
          <Undo className="h-4 w-4" />
        </button>
      </IconHint>
    </>
  );
}
