import { useState } from "react";
import type { BlockedRow, RevertPlan, WriteRow } from "../../state/types";
import { CardButtons, CardError, CardLines, ConfirmShell, type CardVariant } from "./ConfirmShell";
import { changedColumns, formatRows, rowKey } from "./formatRows";
import { guardAnswer } from "./guardAnswer";

type PlanWrite = RevertPlan["writes"][number];

const INVERSE_KIND: Record<string, string> = { insert: "delete", delete: "insert", update: "update" };

/** What reverting a write does to its rows, as lines: the write read backwards. */
function restoreLines(write: PlanWrite): string[] {
  const rows: WriteRow[] = write.rows.map((r) => ({ before: r.after, after: r.before }));
  return formatRows(INVERSE_KIND[write.kind] ?? write.kind, rows, changedColumns(rows));
}

function pairs(values: Record<string, unknown> | null, only?: string[]): string {
  if (!values) return "no row";
  return Object.entries(values)
    .filter(([k]) => !only || only.includes(k))
    .map(([k, v]) => `${k} ${v === null || v === undefined ? "NULL" : typeof v === "object" ? JSON.stringify(v) : String(v)}`)
    .join(", ");
}

function blockedLine(row: BlockedRow): string {
  const columns = row.expected ? Object.keys(row.expected) : undefined;
  const found = row.foundByWrite ? `found by write ${row.foundByWrite}` : "now";
  return `${row.table} ${rowKey(row.key)}: expected ${pairs(row.expected)}, ${found} ${pairs(row.current, columns)}`;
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
  const disabled = busy || plan.answering;

  const answer = async (decision: "revert" | "cancel") => {
    setBusy(true);
    setLocalError(null);
    setLocalError(await guardAnswer(() => onAnswer(decision)));
    setBusy(false);
  };

  if (plan.status === "blocked" || plan.error) {
    const lines = [...plan.blockedRows.map(blockedLine), ...plan.sql];
    return (
      <ConfirmShell variant={variant} title="AurigaSQL wants to revert a change">
        <p className="mb-2 text-danger">{plan.error ?? plan.reason}</p>
        {lines.length > 0 && <CardLines lines={lines} />}
        <CardButtons primary={{ label: "Dismiss", onClick: onDismiss }} />
      </ConfirmShell>
    );
  }

  const cascade = plan.status === "cascade";
  const lines = cascade
    ? plan.writes.flatMap((w, i) => [
        `${i + 1}. ${w.threadLabel ? `${w.threadLabel} · ` : ""}${w.kind} in ${w.table}`,
        ...restoreLines(w).map((line) => `   ${line}`),
      ])
    : plan.writes.flatMap(restoreLines).map((line, i) => `${i + 1}. ${line}`);
  const later = Math.max(1, plan.writes.length - 1);
  const title = cascade
    ? `Reverting this needs ${later} later ${later === 1 ? "change" : "changes"} reverted first`
    : "AurigaSQL wants to revert a change";

  return (
    <ConfirmShell variant={variant} title={title}>
      <p className="mb-2 text-muted">
        {cascade ? "These changes will be reverted, newest first." : "These rows will be restored."}
      </p>
      <CardLines lines={lines} />
      <CardError message={plan.error ?? localError} />
      <CardButtons
        disabled={disabled}
        secondary={{ label: "Cancel", onClick: () => void answer("cancel") }}
        primary={{ label: cascade ? "Revert all" : "Revert", onClick: () => void answer("revert") }}
      />
    </ConfirmShell>
  );
}
