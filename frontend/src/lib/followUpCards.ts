import type { Conversation } from "../state/types";

/** Canvas cards that offer Follow Up. Besides questions, tools, agent questions and answers, a
 *  revert that went through does (it ends its thread, with the reverted Final Result greyed out
 *  above it), and so does a settled write card that ends a finished thread (a declined change,
 *  whose closing words are hidden). A card that still asks the user never does. */
export function canFollowUpFrom(conv: Conversation, node: { kind: string; asking?: boolean; refId?: string }, isLast: boolean): boolean {
  if (conv.provisional) return false;
  switch (node.kind) {
    case "question":
    case "tool":
    case "agent_question":
    case "answer":
      return true;
    case "revert_confirm":
      return !node.asking && !!conv.revertOutcomes?.some((o) => o.revertId === node.refId);
    case "write_confirm": {
      const write = conv.writes?.[node.refId ?? ""];
      return !node.asking && isLast && conv.status === "done" && !!write && write.status !== "pending";
    }
    default:
      return false;
  }
}
