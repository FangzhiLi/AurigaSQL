import { BaseEdge, getSmoothStepPath, type EdgeProps } from "@xyflow/react";
import { FOLLOW_UP_GAP_X } from "../../lib/canvasLayout";

// A follow-up's first card sits this far right of the gap between the parent
// thread and the follow-up column: half the gap, plus the part of an answer
// card that sticks out left of a question card ((560 - 320) / 2).
const TURN_FROM_TARGET = FOLLOW_UP_GAP_X / 2 + 120;

/**
 * Follow-up connector: leaves the card to the right and, when the follow-up
 * is lower (a later sibling), turns down inside the empty gap next to the
 * parent thread instead of curving across the follow-ups above it.
 */
export function FollowUpEdge(props: EdgeProps) {
  const { id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, style, markerEnd } = props;
  const preferred = targetX - TURN_FROM_TARGET;
  const centerX = preferred > sourceX + 16 ? preferred : (sourceX + targetX) / 2;
  const [path] = getSmoothStepPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
    centerX,
    borderRadius: 14,
  });
  return <BaseEdge id={id} path={path} style={style} markerEnd={markerEnd} />;
}
