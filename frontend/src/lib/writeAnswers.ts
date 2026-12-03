import type { Conversation, RevertOutcome, WriteSummary } from "../state/types";

/** The writes a turn applied (or applied and later reverted). The round's result shows their rows
 *  from the write itself: a SELECT for them was unreliable (deleted rows are gone, and repeating
 *  the write's WHERE often matches nothing once the rows are fixed). */
export function changedWrites(conv: Conversation, turn: number): WriteSummary[] {
  return Object.values(conv.writes ?? {}).filter(
    (w) => w.turn === turn && (w.status === "applied" || w.status === "reverted"),
  );
}

/** The writes a revert put back, in the outcome's order; writes the conversation no longer has are skipped. */
export function restoredWrites(conv: Conversation, outcome: RevertOutcome): WriteSummary[] {
  return outcome.writeIds.flatMap((id) => (conv.writes?.[id] ? [conv.writes[id]!] : []));
}

type Node = { kind: string; body?: string; finalAnswer?: boolean };

/** Canvas: a turn that changed data gets a Final Result card for the changed rows. Its closing text
 *  ("Updated 3 rows in orders.") becomes that card; when the turn already has an answer card (an
 *  older turn that ran a SELECT afterwards), the closing text after it is dropped. */
export function withWriteAnswers<T extends Node>(conv: Conversation, nodes: T[]): T[] {
  let turn = -1;
  let changed = false;
  let answered = false;
  const out: T[] = [];
  for (const node of nodes) {
    if (node.kind === "question") {
      turn += 1;
      changed = changedWrites(conv, turn).length > 0;
      answered = false;
    }
    if (changed && node.kind === "answer") answered = true;
    if (changed && node.kind === "agent_text" && node.finalAnswer) {
      if (answered) continue;
      answered = true;
      out.push({ ...node, kind: "answer", finalAnswer: undefined });
      continue;
    }
    out.push(node);
  }
  return out;
}
