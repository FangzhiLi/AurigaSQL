import type { Conversation, RevertPlan } from "../state/types";
import type { ThreadNode } from "./buildNodes";
import type { Round } from "./buildRounds";

/** A confirm node shows only while its write exists or its plan is the current one; a plan the
 *  user started from a Revert button has no timeline item, so it gets a node at the end. */
export function confirmNodesFor(conv: Conversation, nodes: ThreadNode[]): ThreadNode[] {
  const plan = conv.pendingRevert;
  const kept = nodes.filter((node) =>
    node.kind === "write_confirm" ? !!conv.writes?.[node.refId ?? ""]
      : node.kind === "revert_confirm" ? !!plan && plan.revertId === node.refId
        : true);
  if (plan && !kept.some((node) => node.kind === "revert_confirm" && node.refId === plan.revertId)) {
    kept.push({ id: "pending-revert", kind: "revert_confirm", body: "", refId: plan.revertId });
  }
  return kept;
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
