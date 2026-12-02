import { useState } from "react";
import type { WriteSummary } from "../../state/types";
import { cn } from "../../lib/cn";
import { CardButtons, CardError, CardLines, ConfirmShell, type CardVariant } from "./ConfirmShell";
import { changedColumns, formatRows } from "./formatRows";
import { guardAnswer } from "./guardAnswer";

function collapsedLine(write: WriteSummary): string {
  if (write.status === "applied") return `Applied · ${write.kind} ${write.rowCount} rows in ${write.table}`;
  if (write.status === "discarded") {
    return write.reason === "conflict" ? "Not applied: data changed since preview" : "Discarded";
  }
  return "Reverted";
}

/** The agent wants to change data: pending shows the rows and asks; afterwards one collapsed line. */
export function WriteConfirmCard({
  variant,
  write,
  onAnswer,
}: {
  variant: CardVariant;
  write: WriteSummary;
  onAnswer: (decision: "apply" | "discard") => void | Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (write.status !== "pending") {
    return (
      <div className={cn("text-[12px] text-muted", variant === "chat" && "px-1")}>
        {collapsedLine(write)}
        <CardError message={error} />
      </div>
    );
  }

  const answer = async (decision: "apply" | "discard") => {
    setBusy(true);
    setError(null);
    setError(await guardAnswer(() => onAnswer(decision)));
    setBusy(false);
  };
  const lines = formatRows(write.kind, write.rows, changedColumns(write.rows), write.pk)
    .map((line, i) => `${i + 1}. ${line}`);

  return (
    <ConfirmShell variant={variant} title="AurigaSQL wants to change data">
      <p className="mb-2 text-muted">
        {write.kind} {write.rowCount} rows in {write.table}
      </p>
      <CardLines lines={lines} />
      <CardError message={error} />
      <CardButtons
        disabled={busy}
        secondary={{ label: "Don't apply", onClick: () => void answer("discard") }}
        primary={{ label: "Apply", onClick: () => void answer("apply") }}
      />
    </ConfirmShell>
  );
}
