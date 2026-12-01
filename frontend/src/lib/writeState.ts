import type { Conversation } from "../state/types";

export type RevertButtonState = {
  status: "none" | "available" | "reverted" | "waiting";
  writeIds: string[];
};

/** State of one round's "Revert" button, from the writes the agent made in that turn. */
export function revertStateForTurn(conv: Conversation, turn: number): RevertButtonState {
  const writes = Object.values(conv.writes ?? {}).filter((w) => w.turn === turn);
  const settled = writes.filter((w) => w.status === "applied" || w.status === "reverted");
  const waiting = writes.some((w) => w.status === "pending")
    || (conv.pendingRevert?.writes.some((pw) => writes.some((w) => w.writeId === pw.writeId)) ?? false);
  if (waiting) return { status: "waiting", writeIds: settled.map((w) => w.writeId) };
  if (settled.length === 0) return { status: "none", writeIds: [] };
  const allReverted = settled.every((w) => w.status === "reverted");
  return {
    status: allReverted ? "reverted" : "available",
    writeIds: settled.filter((w) => w.status === "applied").map((w) => w.writeId),
  };
}
