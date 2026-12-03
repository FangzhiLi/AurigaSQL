import { cn } from "../../lib/cn";
import type { WriteSummary } from "../../state/types";
import type { CardVariant } from "./ConfirmShell";
import { restoredLine } from "./rowTable";
import { WriteRowsResult } from "./WriteRowsResult";

/** A revert that went through: "3 rows restored", then the rows it put back (when the conversation
 *  still has the reverted writes; older saved conversations show only the line). */
export function RevertOutcomeLine({
  variant,
  restoredRows,
  writes,
}: {
  variant: CardVariant;
  restoredRows: number;
  writes: WriteSummary[];
}) {
  const line = <div className={cn("text-[12px] text-muted", variant === "chat" && "px-1")}>{restoredLine(restoredRows)}</div>;
  if (writes.length === 0) return line;
  return (
    <div className="flex flex-col gap-2">
      {line}
      <WriteRowsResult writes={writes} variant={variant} restore />
    </div>
  );
}
