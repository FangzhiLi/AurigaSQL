import type { Conversation, WriteSummary } from "../state/types";

/** The deletes a turn applied (or applied and later reverted). Their rows are gone from the table,
 *  so the round's result shows them from the write itself instead of a SELECT. */
export function deletedWrites(conv: Conversation, turn: number): WriteSummary[] {
  return Object.values(conv.writes ?? {}).filter(
    (w) => w.turn === turn && w.kind === "delete" && (w.status === "applied" || w.status === "reverted"),
  );
}

type Node = { kind: string; body?: string; finalAnswer?: boolean };

/** Canvas: a turn that deleted rows gets a Final Result card for them. Its closing text ("Deleted 3
 *  rows from orders.") becomes that card; when the turn already has an answer card (an older turn
 *  that ran a SELECT for the deleted rows), the closing text after it is dropped. */
export function withDeleteAnswers<T extends Node>(conv: Conversation, nodes: T[]): T[] {
  let turn = -1;
  let deleted = false;
  let answered = false;
  const out: T[] = [];
  for (const node of nodes) {
    if (node.kind === "question") {
      turn += 1;
      deleted = deletedWrites(conv, turn).length > 0;
      answered = false;
    }
    if (deleted && node.kind === "answer") answered = true;
    if (deleted && node.kind === "agent_text" && node.finalAnswer) {
      if (answered) continue;
      answered = true;
      out.push({ ...node, kind: "answer", finalAnswer: undefined });
      continue;
    }
    out.push(node);
  }
  return out;
}
