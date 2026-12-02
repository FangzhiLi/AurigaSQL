import { useState } from "react";
import { TriangleAlert, Undo } from "lucide-react";
import type { BlockedRow, RevertPlan, WriteRow } from "../../state/types";
import { BubblePop, usePopDismiss } from "./BubblePop";
import { CardButtons, CardError, CardLines, ConfirmShell, type CardVariant } from "./ConfirmShell";
import { rowKey, show } from "./formatRows";
import { guardAnswer } from "./guardAnswer";
import { RowDiffTable } from "./RowDiffTable";
import { diffTable, rowsLabel } from "./rowTable";

type PlanWrite = RevertPlan["writes"][number];

const INVERSE_KIND: Record<string, string> = { insert: "delete", delete: "insert", update: "update" };

/** What reverting a write does to its rows, as a table: the write read backwards. */
function restoreTable(write: PlanWrite) {
  const rows: WriteRow[] = write.rows.map((r) => ({ before: r.after, after: r.before }));
  return diffTable(INVERSE_KIND[write.kind] ?? write.kind, rows, write.pk);
}

function pairs(values: Record<string, unknown> | null, only?: string[]): string {
  if (!values) return "no row";
  return Object.entries(values)
    .filter(([k]) => !only || only.includes(k))
    .map(([k, v]) => `${k} ${show(v)}`)
    .join(", ");
}

function blockedLine(row: BlockedRow): string {
  const columns = row.expected ? Object.keys(row.expected) : undefined;
  const found = row.foundByWrite ? `found by write ${row.foundByWrite}` : "now";
  return `${row.table} ${rowKey(row.key, Object.keys(row.key))}: expected ${pairs(row.expected)}, ${found} ${pairs(row.current, columns)}`;
}

/** "Revert 3 rows in orders?" when every write is on one table, "Revert 5 rows?" otherwise. */
function revertQuestion(writes: PlanWrite[]): string {
  const rows = writes.reduce((n, w) => n + w.rows.length, 0);
  const tables = new Set(writes.map((w) => w.table));
  return tables.size === 1 ? `Revert ${rowsLabel(rows)} in ${writes[0]!.table}?` : `Revert ${rowsLabel(rows)}?`;
}

/** A revert plan waiting for the user: ok and cascade ask; blocked and failed plans explain and dismiss. */
export function RevertConfirmCard({
  variant,
  plan,
  onAnswer,
  onDismiss,
}: {
  variant: CardVariant;
  plan: RevertPlan;
  onAnswer: (decision: "revert" | "cancel") => void | Promise<void>;
  onDismiss: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const pop = usePopDismiss();
  const disabled = busy || plan.answering;

  if (plan.status === "blocked" || plan.error) {
    const lines = [...plan.blockedRows.map(blockedLine), ...plan.sql].map((line, i) => `${i + 1}. ${line}`);
    return (
      <ConfirmShell
        variant={variant}
        title="Can't revert this change"
        status="Nothing was changed"
        icon={<TriangleAlert className="h-4 w-4" />}
      >
        <p className="mb-2 text-danger">{plan.error ?? plan.reason}</p>
        {lines.length > 0 && <CardLines lines={lines} />}
        <CardButtons primary={{ label: "Dismiss", onClick: onDismiss }} />
      </ConfirmShell>
    );
  }
  if (pop.phase === "popped") return null;

  const revert = async () => {
    setBusy(true);
    setLocalError(null);
    setLocalError(await guardAnswer(() => onAnswer("revert")));
    setBusy(false);
  };
  const cancel = async () => {
    setBusy(true);
    setLocalError(null);
    // Cancelling clears the plan (and this card) at once, so the pop plays first.
    setLocalError(await pop.run(() => guardAnswer(() => onAnswer("cancel")), true));
    setBusy(false);
  };

  const cascade = plan.status === "cascade";
  const later = Math.max(1, plan.writes.length - plan.targetIds.length);
  const title = cascade ? `Revert this and ${later} later ${later === 1 ? "change" : "changes"}?` : revertQuestion(plan.writes);
  const labelled = cascade || plan.writes.length > 1;

  return (
    <BubblePop popping={pop.phase === "popping"}>
      <ConfirmShell variant={variant} title={title} status="Revert · paused until you answer" icon={<Undo className="h-4 w-4" />}>
        {cascade && (
          <p className="mb-2 text-muted">Later changes touched the same rows, so they are reverted too, newest first.</p>
        )}
        <div className="flex flex-col gap-2">
          {plan.writes.map((w) => (
            <div key={w.writeId}>
              {labelled && (
                <div className="mb-1 text-[12px] font-medium text-muted">
                  {`${w.threadLabel ? `${w.threadLabel} · ` : ""}${w.kind} in ${w.table}`}
                </div>
              )}
              <RowDiffTable table={restoreTable(w)} />
            </div>
          ))}
        </div>
        <CardError message={localError} />
        <CardButtons
          disabled={disabled}
          note="Nothing changes until you confirm"
          secondary={{ label: "Cancel", onClick: () => void cancel() }}
          primary={{ label: cascade ? "Revert all" : "Revert", onClick: () => void revert() }}
        />
      </ConfirmShell>
    </BubblePop>
  );
}
