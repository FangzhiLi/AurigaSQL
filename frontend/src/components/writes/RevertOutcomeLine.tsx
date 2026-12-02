import { cn } from "../../lib/cn";
import type { CardVariant } from "./ConfirmShell";
import { restoredLine } from "./rowTable";

/** A revert that went through, collapsed to one line like a settled write card: "3 rows restored". */
export function RevertOutcomeLine({ variant, restoredRows }: { variant: CardVariant; restoredRows: number }) {
  return (
    <div className={cn("text-[12px] text-muted", variant === "chat" && "px-1")}>
      {restoredLine(restoredRows)}
    </div>
  );
}
