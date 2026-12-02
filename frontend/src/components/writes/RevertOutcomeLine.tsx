import { cn } from "../../lib/cn";
import type { CardVariant } from "./ConfirmShell";

/** A revert that went through, collapsed to one line like a settled write card. */
export function RevertOutcomeLine({ variant, restoredRows }: { variant: CardVariant; restoredRows: number }) {
  return (
    <div className={cn("text-[12px] text-muted", variant === "chat" && "px-1")}>
      {`Reverted · ${restoredRows} ${restoredRows === 1 ? "row" : "rows"} restored`}
    </div>
  );
}
