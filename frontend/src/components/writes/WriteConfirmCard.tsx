import { useState } from "react";
import type { WriteSummary } from "../../state/types";
import { cn } from "../../lib/cn";
import { BubblePop, usePopDismiss } from "./BubblePop";
import { CardButtons, CardError, ConfirmShell, type CardVariant } from "./ConfirmShell";
import { guardAnswer } from "./guardAnswer";
import { RowDiffTable } from "./RowDiffTable";
import { diffTable, writeAction, writeDone, writeQuestion } from "./rowTable";

export const DISCARDED_LINE = "Discarded · nothing was changed";
export const PROCESSING_LINE = "Processing…";

/** The settled card as one muted line. A reverted write still reads "Updated …" in chat: the
 *  round's grey frame and its "Reverted" tag say it was undone. */
function collapsedLine(write: WriteSummary, variant: CardVariant): string {
  if (write.status === "discarded") {
    return write.reason === "conflict" ? "Not applied: data changed since preview" : DISCARDED_LINE;
  }
  if (write.status === "applied" || variant === "chat") return writeDone(write.kind, write.rowCount, write.table);
  return "Reverted";
}

/** After Don't apply the agent still finishes its turn; until it does, the card reads "Processing…". */
function Processing({ variant }: { variant: CardVariant }) {
  return (
    <div className={cn("text-[12px] text-muted", variant === "chat" && "px-1")} role="status">
      {PROCESSING_LINE}
    </div>
  );
}

function Line({ text, variant, error }: { text: string; variant: CardVariant; error?: string | null }) {
  return (
    <div className={cn("text-[12px] text-muted", variant === "chat" && "px-1")}>
      {text}
      <CardError message={error} />
    </div>
  );
}

/** The agent wants to change data: pending shows the rows and asks; afterwards one line (or none). */
export function WriteConfirmCard({
  variant,
  write,
  onAnswer,
  settling = false,
}: {
  variant: CardVariant;
  write: WriteSummary;
  onAnswer: (decision: "apply" | "discard") => void | Promise<void>;
  settling?: boolean; // the agent is still finishing this write's turn
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pop = usePopDismiss();

  const declined = (write.status === "pending" && pop.phase === "popped")
    || (write.status === "discarded" && write.reason !== "conflict" && pop.phase !== "popping");
  if (declined) return settling ? <Processing variant={variant} /> : <Line text={DISCARDED_LINE} variant={variant} />;
  // In chat the "Updated 3 rows in orders" line waits for the round's result, like the round's frame.
  if (write.status === "applied" && variant === "chat" && settling) return null;
  if (write.status !== "pending" && pop.phase !== "popping") {
    return <Line text={collapsedLine(write, variant)} variant={variant} error={error} />;
  }

  const apply = async () => {
    setBusy(true);
    setError(null);
    setError(await guardAnswer(() => onAnswer("apply")));
    setBusy(false);
  };
  const discard = async () => {
    setBusy(true);
    setError(null);
    // Answer after the pop: the answer resumes the agent, and its progress card would show under the popping card.
    setError(await pop.run(() => guardAnswer(() => onAnswer("discard")), true));
    setBusy(false);
  };

  return (
    <BubblePop popping={pop.phase === "popping"}>
      <ConfirmShell
        variant={variant}
        title={writeQuestion(write.kind, write.rowCount, write.table)}
      >
        <RowDiffTable table={diffTable(write.kind, write.rows, write.pk)} />
        <CardError message={error} />
        <CardButtons
          disabled={busy}
          note="Nothing changes until you confirm"
          secondary={{ label: "Don't apply", onClick: () => void discard() }}
          primary={{ label: writeAction(write.kind, write.rowCount), onClick: () => void apply() }}
        />
      </ConfirmShell>
    </BubblePop>
  );
}
