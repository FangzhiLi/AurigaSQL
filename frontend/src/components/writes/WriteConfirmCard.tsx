import { useState } from "react";
import { Pencil } from "lucide-react";
import type { WriteSummary } from "../../state/types";
import { cn } from "../../lib/cn";
import { BubblePop, usePopDismiss } from "./BubblePop";
import { CardButtons, CardError, ConfirmShell, type CardVariant } from "./ConfirmShell";
import { guardAnswer } from "./guardAnswer";
import { RowDiffTable } from "./RowDiffTable";
import { diffTable, writeAction, writeDone, writeQuestion } from "./rowTable";
import { showDemoReset } from "../../lib/demoReset";

/** The rest of the demo-copy note: it points at Reset only when the UI offers it. */
function demoNoteTail(): string {
  return showDemoReset() ? ". Reset it anytime from the Data Source panel." : "; the original demo data stays safe.";
}

export const DISCARDED_LINE = "You declined this change · nothing was changed";

/** The settled card as one muted line. A reset write reads "Updated …" like an applied one. A
 *  reverted write still reads "Updated …" in chat: the round's grey frame and its "Reverted" tag
 *  say it was undone. */
function collapsedLine(write: WriteSummary, variant: CardVariant): string {
  if (write.status === "discarded") {
    return write.reason === "conflict" ? "Not applied: data changed since preview" : DISCARDED_LINE;
  }
  if (write.status === "applied" || write.status === "reset" || variant === "chat") return writeDone(write.kind, write.rowCount, write.table);
  return "Reverted";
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
  demoCopyOf,
}: {
  variant: CardVariant;
  write: WriteSummary;
  onAnswer: (decision: "apply" | "discard") => void | Promise<void>;
  settling?: boolean; // the agent is still finishing this write's turn
  demoCopyOf?: string; // display name of the demo source: the change goes to the user's copy of it
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pop = usePopDismiss();

  const declined = (write.status === "pending" && pop.phase === "popped")
    || (write.status === "discarded" && write.reason !== "conflict" && pop.phase !== "popping");
  // Don't apply ends the turn on the server right away, so the card settles as soon as the burst is over.
  if (declined) return <Line text={DISCARDED_LINE} variant={variant} />;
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
        {demoCopyOf && (
          <div className="mt-3 flex items-center gap-1.5 text-[12px] text-accent">
            <Pencil className="h-3 w-3 shrink-0" />
            <span className="min-w-0 truncate" title={`This only changes your copy of ${demoCopyOf}${demoNoteTail()}`}>
              This only changes your copy of <b>{demoCopyOf}</b>{demoNoteTail()}
            </span>
          </div>
        )}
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
