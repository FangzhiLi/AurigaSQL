import type { Conversation, RevertPlan } from "../state/types";
import type { ThreadNode } from "./buildNodes";
import type { Round } from "./buildRounds";

/** A confirm node shows only while its write exists or its plan is the current one; a plan the
 *  user started from a Revert button has no timeline item, so it gets a node at the end. */
export function confirmNodesFor(conv: Conversation, nodes: ThreadNode[]): ThreadNode[] {
  const plan = conv.pendingRevert;
  const outcomes = conv.revertOutcomes ?? [];
  const kept = nodes.filter((node) =>
    node.kind === "write_confirm" ? !!conv.writes?.[node.refId ?? ""]
      : node.kind === "revert_confirm"
        ? (!!plan && plan.revertId === node.refId) || outcomes.some((o) => o.revertId === node.refId)
        : true);
  // A settled button-started revert has no timeline item: show its line at the end of its round.
  for (const outcome of outcomes) {
    if (kept.some((node) => node.kind === "revert_confirm" && node.refId === outcome.revertId)) continue;
    let questions = 0;
    const nextRound = kept.findIndex((node) => node.kind === "question" && questions++ === outcome.turn + 1);
    const at = nextRound < 0 ? kept.length : nextRound;
    kept.splice(at, 0, { id: `revert-outcome-${outcome.revertId}`, kind: "revert_confirm", body: "", refId: outcome.revertId });
  }
  if (plan && !kept.some((node) => node.kind === "revert_confirm" && node.refId === plan.revertId)) {
    kept.push({ id: "pending-revert", kind: "revert_confirm", body: "", refId: plan.revertId });
  }
  return kept.map((node) => {
    const asking = node.kind === "write_confirm" ? conv.writes?.[node.refId ?? ""]?.status === "pending"
      : node.kind === "revert_confirm" ? !!plan && plan.revertId === node.refId
        : false;
    if (asking) return { ...node, asking };
    // A settled revert shows the rows it restored, at the answer width.
    const outcome = node.kind === "revert_confirm" ? outcomes.find((o) => o.revertId === node.refId) : undefined;
    return outcome && outcome.writeIds.some((id) => conv.writes?.[id]) ? { ...node, wide: true } : node;
  });
}

/** Where chat shows the pending revert card: in the round that asked for it, or (button-started)
 *  after the last round's products. */
export function revertPlacement(
  plan: RevertPlan | null | undefined,
  rounds: Round[],
): { round: number; afterProducts: boolean } | null {
  if (!plan) return null;
  const asked = rounds.findIndex((r) => r.revertIds.includes(plan.revertId));
  if (asked >= 0) return { round: asked, afterProducts: false };
  return plan.startedByButton && rounds.length > 0 ? { round: rounds.length - 1, afterProducts: true } : null;
}
