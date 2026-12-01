import type { BlockedRow, Conversation, RevertPlan, WriteSummary } from "../state/types";

const STATUS_RANK: Record<WriteSummary["status"], number> = { pending: 0, applied: 1, discarded: 1, reverted: 2 };

/** True when a write status must not replace the current one (a newer fact is already known). */
export function isStale(next: WriteSummary["status"], current: WriteSummary["status"]): boolean {
  return STATUS_RANK[next] < STATUS_RANK[current];
}

/** A plan still waiting on, or being answered by, the user. Blocked and failed plans are not. */
export function isLivePlan(plan: RevertPlan | null | undefined): plan is RevertPlan {
  return !!plan && plan.status !== "blocked" && !plan.error;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

/** Backend blocked_rows (snake_case) to BlockedRow[]; anything malformed is skipped. */
export function toBlockedRows(value: unknown): BlockedRow[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    const row = asRecord(item);
    if (!row || typeof row.table !== "string") return [];
    return [{
      table: row.table, key: asRecord(row.key) ?? {}, expected: asRecord(row.expected), current: asRecord(row.current),
      foundByWrite: typeof row.found_by_write === "string" ? row.found_by_write : null,
    }];
  });
}

export type RevertButtonState = {
  status: "none" | "available" | "reverted" | "waiting";
  writeIds: string[];
};

/** State of one round's "Revert" button, from the writes the agent made in that turn. */
export function revertStateForTurn(conv: Conversation, turn: number): RevertButtonState {
  const writes = Object.values(conv.writes ?? {}).filter((w) => w.turn === turn);
  const settled = writes.filter((w) => w.status === "applied" || w.status === "reverted");
  const waiting = writes.some((w) => w.status === "pending")
    || (isLivePlan(conv.pendingRevert) && conv.pendingRevert.writes.some((pw) => writes.some((w) => w.writeId === pw.writeId)));
  if (waiting) return { status: "waiting", writeIds: settled.map((w) => w.writeId) };
  if (settled.length === 0) return { status: "none", writeIds: [] };
  const allReverted = settled.every((w) => w.status === "reverted");
  return {
    status: allReverted ? "reverted" : "available",
    writeIds: settled.filter((w) => w.status === "applied").map((w) => w.writeId),
  };
}

/** Tooltip for a Revert control in each state. */
export function revertTooltip(status: RevertButtonState["status"]): string {
  switch (status) {
    case "none": return "No data changed in this round";
    case "reverted": return "Already reverted";
    case "waiting": return "Waiting for confirmation";
    default: return "Revert this change";
  }
}

/** True once every applied write of the turn has been reverted (and there is at least one). */
export function isTurnReverted(conv: Conversation, turn: number): boolean {
  return revertStateForTurn(conv, turn).status === "reverted";
}
