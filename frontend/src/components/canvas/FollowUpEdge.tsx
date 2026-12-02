import { BaseEdge, getBezierPath, type EdgeProps } from "@xyflow/react";

// A follow-up's answer card sticks out 120px left of its first (question)
// card; the connector runs down just left of that, inside the gap between
// the parent thread and the follow-up column.
const CHANNEL_FROM_TARGET = 128;
// Below twice this height difference, one smooth S across the whole span looks better.
const MIN_BEND = 24;
// Largest vertical radius of each bend.
const MAX_BEND = 140;
// How far the control points pull along each tangent (≈ a quarter ellipse).
const PULL = 0.55;

/**
 * Follow-up connector: a smooth curve that leaves the card to the right,
 * bends down into the gap beside the parent thread, and bends into the
 * follow-up from the left, so it never sweeps across the follow-ups above.
 */
export function FollowUpEdge(props: EdgeProps) {
  const { id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, style, markerEnd } = props;
  const dy = targetY - sourceY;
  const channelX = targetX - CHANNEL_FROM_TARGET;

  // Level (or nearly) with the card, or no gap to run down in (a dragged follow-up): plain curve.
  if (Math.abs(dy) < 2 * MIN_BEND || channelX < sourceX + 16) {
    const [path] = getBezierPath({ sourceX, sourceY, sourcePosition, targetX, targetY, targetPosition });
    return <BaseEdge id={id} path={path} style={style} markerEnd={markerEnd} />;
  }

  const dir = Math.sign(dy);
  const bend = Math.min(Math.abs(dy) / 2, MAX_BEND) * dir;
  const firstX = channelX - sourceX;
  const lastX = targetX - channelX;
  const path = [
    `M ${sourceX} ${sourceY}`,
    // Out of the card, turning down into the gap.
    `C ${sourceX + firstX * PULL} ${sourceY}, ${channelX} ${sourceY + bend * (1 - PULL)}, ${channelX} ${sourceY + bend}`,
    `L ${channelX} ${targetY - bend}`,
    // Down the gap, turning into the follow-up.
    `C ${channelX} ${targetY - bend * (1 - PULL)}, ${targetX - lastX * PULL} ${targetY}, ${targetX} ${targetY}`,
  ].join(" ");
  return <BaseEdge id={id} path={path} style={style} markerEnd={markerEnd} />;
}
