export type CanvasLayoutBlocker = {
  top: number;
  bottom: number;
  left: number;
  right: number;
};

function isFiniteBlocker(blocker: CanvasLayoutBlocker) {
  return (
    Number.isFinite(blocker.top) &&
    Number.isFinite(blocker.bottom) &&
    Number.isFinite(blocker.left) &&
    Number.isFinite(blocker.right) &&
    blocker.bottom >= blocker.top &&
    blocker.right >= blocker.left
  );
}

function rangesOverlap(aStart: number, aEnd: number, bStart: number, bEnd: number) {
  return aStart < bEnd && bStart < aEnd;
}

export function resolveCanvasRowY(
  desiredY: number,
  rowHeight: number,
  rowGap: number,
  rowLeft: number,
  rowRight: number,
  blockers: CanvasLayoutBlocker[],
) {
  const safeDesiredY = Number.isFinite(desiredY) ? desiredY : 0;
  const safeRowHeight = Number.isFinite(rowHeight) && rowHeight > 0 ? rowHeight : 1;
  const safeRowGap = Number.isFinite(rowGap) && rowGap >= 0 ? rowGap : 0;
  if (!Number.isFinite(rowLeft) || !Number.isFinite(rowRight) || rowRight < rowLeft) {
    return safeDesiredY;
  }

  const ordered = blockers
    .filter(
      (blocker) =>
        isFiniteBlocker(blocker) &&
        rangesOverlap(rowLeft, rowRight, blocker.left, blocker.right),
    )
    .sort((a, b) => a.top - b.top || a.bottom - b.bottom);

  let rowY = safeDesiredY;
  for (const blocker of ordered) {
    if (blocker.bottom <= rowY - safeRowGap) continue;
    if (blocker.top >= rowY + safeRowHeight + safeRowGap) break;
    rowY = blocker.bottom + safeRowGap;
  }
  return rowY;
}

// ---------------------------------------------------------------------------
// Thread layout
//
// A thread is laid out as one block: its cards stack down a vertical axis and
// never interleave with anything else. Where a thread sits is data, not a
// result of render order:
//   - a root thread stores its axis centre and top (absolute flow coordinates);
//   - a follow-up stores its offset from the parent's axis and from the top of
//     the card it continues from, so it moves with that card.
// Blocks that overlap after content grows are pushed down for display only;
// the stored anchors never change unless the user drags.
// ---------------------------------------------------------------------------

export type CanvasBox = CanvasLayoutBlocker;

export type LayoutCard = {
  id: string;
  height: number;
  /** Rendered width, for collisions. */
  width: number;
  /** Width the card is centred on the thread axis by. */
  alignWidth: number;
  /** Widest the card can become (an expanded tool group), for placing neighbours. */
  reserveWidth: number;
};

export type LayoutThread = {
  id: string;
  /** The card in the parent thread this follow-up continues from (canvas card id). */
  parent?: { threadId: string; cardId: string };
  cards: LayoutCard[];
  /** Vertical gap between this thread's cards. */
  gap: number;
};

export type RootAnchor = { cx: number; top: number };
export type ChildAnchor = { dx: number; dy: number };
export type ThreadAnchor = RootAnchor | ChildAnchor;

export function isRootAnchor(anchor: ThreadAnchor): anchor is RootAnchor {
  return "cx" in anchor;
}

export type LayoutObstacle = { id: string; box: CanvasBox };

export type ThreadPlacement = { cx: number; top: number; box: CanvasBox; reserve: CanvasBox };

export type CanvasLayoutResult = {
  cards: Record<string, { x: number; y: number }>;
  threads: Record<string, ThreadPlacement>;
  obstacles: Record<string, CanvasBox>;
};

export const BLOCK_GAP = 48;

type RelativeThread = {
  cards: Array<{ id: string; x: number; y: number }>;
  box: CanvasBox;
  reserve: CanvasBox;
  cardTop: Map<string, number>;
};

function relativeThread(thread: LayoutThread): RelativeThread {
  let cursor = 0;
  let left = Infinity;
  let right = -Infinity;
  let reserveRight = -Infinity;
  const cards: RelativeThread["cards"] = [];
  const cardTop = new Map<string, number>();
  thread.cards.forEach((card) => {
    const x = -card.alignWidth / 2;
    cards.push({ id: card.id, x, y: cursor });
    cardTop.set(card.id, cursor);
    left = Math.min(left, x);
    right = Math.max(right, x + card.width);
    reserveRight = Math.max(reserveRight, x + card.reserveWidth);
    cursor += card.height + thread.gap;
  });
  if (cards.length === 0) {
    left = 0;
    right = 0;
    reserveRight = 0;
  }
  const bottom = Math.max(0, cursor - thread.gap);
  return {
    cards,
    box: { left, right, top: 0, bottom },
    reserve: { left, right: Math.max(right, reserveRight), top: 0, bottom },
    cardTop,
  };
}

function shiftBox(box: CanvasBox, dx: number, dy: number): CanvasBox {
  return { left: box.left + dx, right: box.right + dx, top: box.top + dy, bottom: box.bottom + dy };
}

/** Smallest downward shift that keeps every box clear of the placed ones. */
function pushDown(boxes: CanvasBox[], placed: CanvasBox[], gap: number) {
  let dy = 0;
  let changed = true;
  let guard = 0;
  while (changed && guard++ < 10_000) {
    changed = false;
    for (const box of boxes) {
      for (const other of placed) {
        if (!rangesOverlap(box.left, box.right, other.left, other.right)) continue;
        const top = box.top + dy;
        const bottom = box.bottom + dy;
        if (top < other.bottom + gap && other.top < bottom + gap) {
          dy = other.bottom + gap - box.top;
          changed = true;
        }
      }
    }
  }
  return dy;
}

export function layoutCanvas(input: {
  threads: LayoutThread[];
  anchors: Record<string, ThreadAnchor>;
  obstacles?: LayoutObstacle[];
  gap?: number;
}): CanvasLayoutResult {
  const gap = input.gap ?? BLOCK_GAP;
  const byId = new Map(input.threads.map((thread) => [thread.id, thread]));
  const order = new Map(input.threads.map((thread, index) => [thread.id, index]));
  const relative = new Map(input.threads.map((thread) => [thread.id, relativeThread(thread)]));

  const children = new Map<string, LayoutThread[]>();
  const roots: LayoutThread[] = [];
  input.threads.forEach((thread) => {
    const anchor = input.anchors[thread.id];
    if (!anchor) return;
    const parent = thread.parent ? byId.get(thread.parent.threadId) : undefined;
    if (parent && input.anchors[parent.id]) {
      children.set(parent.id, [...(children.get(parent.id) ?? []), thread]);
    } else if (isRootAnchor(anchor)) {
      roots.push(thread);
    }
  });
  // Siblings in the order of the card they hang from, then by creation.
  children.forEach((list, parentId) => {
    const parentCards = byId.get(parentId)!.cards.map((card) => card.id);
    list.sort((a, b) => {
      const ai = parentCards.indexOf(a.parent!.cardId);
      const bi = parentCards.indexOf(b.parent!.cardId);
      return ai - bi || order.get(a.id)! - order.get(b.id)!;
    });
  });

  type Cluster = { placements: Map<string, ThreadPlacement>; sortTop: number; sortCx: number };

  function buildCluster(root: LayoutThread, rootAnchor: RootAnchor): Cluster {
    const placements = new Map<string, ThreadPlacement>();
    const placedBoxes: CanvasBox[] = [];
    const place = (thread: LayoutThread, cx: number, desiredTop: number) => {
      const rel = relative.get(thread.id)!;
      const top = resolveCanvasRowY(desiredTop, rel.box.bottom, gap, cx + rel.box.left, cx + rel.box.right, placedBoxes);
      const box = shiftBox(rel.box, cx, top);
      placements.set(thread.id, { cx, top, box, reserve: shiftBox(rel.reserve, cx, top) });
      placedBoxes.push(box);
      (children.get(thread.id) ?? []).forEach((child) => {
        const anchor = input.anchors[child.id]!;
        if (isRootAnchor(anchor)) {
          place(child, anchor.cx, anchor.top);
          return;
        }
        const anchorTop = rel.cardTop.get(child.parent!.cardId) ?? 0;
        place(child, cx + anchor.dx, top + anchorTop + anchor.dy);
      });
    };
    place(root, rootAnchor.cx, rootAnchor.top);
    return { placements, sortTop: rootAnchor.top, sortCx: rootAnchor.cx };
  }

  type SweepItem =
    | { kind: "cluster"; cluster: Cluster; sortTop: number; sortCx: number }
    | { kind: "obstacle"; obstacle: LayoutObstacle; sortTop: number; sortCx: number };

  const items: SweepItem[] = [
    ...roots.map((root) => {
      const cluster = buildCluster(root, input.anchors[root.id] as RootAnchor);
      return { kind: "cluster" as const, cluster, sortTop: cluster.sortTop, sortCx: cluster.sortCx };
    }),
    ...(input.obstacles ?? []).map((obstacle) => ({
      kind: "obstacle" as const,
      obstacle,
      sortTop: obstacle.box.top,
      sortCx: (obstacle.box.left + obstacle.box.right) / 2,
    })),
  ].sort((a, b) => a.sortTop - b.sortTop || a.sortCx - b.sortCx);

  const result: CanvasLayoutResult = { cards: {}, threads: {}, obstacles: {} };
  const placed: CanvasBox[] = [];
  items.forEach((item) => {
    if (item.kind === "obstacle") {
      const dy = pushDown([item.obstacle.box], placed, gap);
      const box = shiftBox(item.obstacle.box, 0, dy);
      result.obstacles[item.obstacle.id] = box;
      placed.push(box);
      return;
    }
    const boxes = [...item.cluster.placements.values()].map((placement) => placement.box);
    const dy = pushDown(boxes, placed, gap);
    item.cluster.placements.forEach((placement, threadId) => {
      const shifted: ThreadPlacement = {
        cx: placement.cx,
        top: placement.top + dy,
        box: shiftBox(placement.box, 0, dy),
        reserve: shiftBox(placement.reserve, 0, dy),
      };
      result.threads[threadId] = shifted;
      placed.push(shifted.box);
      relative.get(threadId)!.cards.forEach((card) => {
        result.cards[card.id] = { x: shifted.cx + card.x, y: shifted.top + card.y };
      });
    });
  });
  return result;
}

// ---------------------------------------------------------------------------
// Placing new content
// ---------------------------------------------------------------------------

export type SpotCandidate = { cx: number; top: number };

/** The first candidate whose box (centred on cx) clears every occupied box by `gap`. */
export function findFreeSpot(
  candidates: SpotCandidate[],
  size: { width: number; height: number },
  occupied: CanvasBox[],
  gap = BLOCK_GAP,
): SpotCandidate | null {
  const finite = occupied.filter(isFiniteBlocker);
  for (const candidate of candidates) {
    if (!Number.isFinite(candidate.cx) || !Number.isFinite(candidate.top)) continue;
    const left = candidate.cx - size.width / 2;
    const right = candidate.cx + size.width / 2;
    const bottom = candidate.top + size.height;
    const clear = finite.every(
      (box) =>
        !rangesOverlap(left - gap, right + gap, box.left, box.right) ||
        !rangesOverlap(candidate.top - gap, bottom + gap, box.top, box.bottom),
    );
    if (clear) return candidate;
  }
  return null;
}

/** First top at or below `top` where a box of `size` centred on cx fits. */
function firstFreeTop(top: number, size: { width: number; height: number }, cx: number, occupied: CanvasBox[], gap: number) {
  return resolveCanvasRowY(top, size.height, gap, cx - size.width / 2 - gap, cx + size.width / 2 + gap, occupied);
}

export const FOLLOW_UP_GAP_X = 80;
export const FOLLOW_UP_MAX_SLIDE = 240;

/**
 * Where a follow-up of a card goes, best first: level with the card, to the
 * right of the parent thread; then under its existing siblings; then a short
 * slide down; then further right, still level with the card. It never slides
 * far down past unrelated threads, which would make it look like their
 * continuation.
 */
export function followUpSpot(input: {
  parentReserve: CanvasBox;
  anchorTop: number;
  siblingBoxes: CanvasBox[];
  size: { width: number; height: number };
  occupied: CanvasBox[];
  gap?: number;
}): SpotCandidate {
  const gap = input.gap ?? BLOCK_GAP;
  const columnStep = input.size.width + FOLLOW_UP_GAP_X;
  const firstCx = input.parentReserve.right + FOLLOW_UP_GAP_X + input.size.width / 2;
  const candidates: SpotCandidate[] = [];
  const siblingsBottom = input.siblingBoxes.length
    ? Math.max(...input.siblingBoxes.map((box) => box.bottom))
    : null;
  for (let column = 0; column < 6; column++) {
    const cx = firstCx + column * columnStep;
    candidates.push({ cx, top: input.anchorTop });
    if (column === 0 && siblingsBottom !== null) candidates.push({ cx, top: siblingsBottom + gap });
    const slid = firstFreeTop(input.anchorTop, input.size, cx, input.occupied, gap);
    if (slid - input.anchorTop <= FOLLOW_UP_MAX_SLIDE) candidates.push({ cx, top: slid });
  }
  return (
    findFreeSpot(candidates, input.size, input.occupied, gap) ?? {
      cx: firstCx,
      top: firstFreeTop(input.anchorTop, input.size, firstCx, input.occupied, gap),
    }
  );
}

/**
 * Where a new question box goes: the preferred spot (usually the middle of the
 * view) if it is free, else the nearest free spot to the right, below, or to
 * the left; else to the right of everything.
 */
export function composerSpot(input: {
  preferred: SpotCandidate;
  size: { width: number; height: number };
  occupied: CanvasBox[];
  gap?: number;
}): SpotCandidate {
  const gap = input.gap ?? BLOCK_GAP;
  const stepX = input.size.width + gap;
  const stepY = input.size.height + gap;
  const { cx, top } = input.preferred;
  const candidates: SpotCandidate[] = [{ cx, top }];
  for (let k = 1; k <= 6; k++) {
    candidates.push({ cx: cx + k * stepX, top }, { cx, top: top + k * stepY }, { cx: cx - k * stepX, top });
  }
  const found = findFreeSpot(candidates, input.size, input.occupied, gap);
  if (found) return found;
  const finite = input.occupied.filter(isFiniteBlocker);
  const rightmost = finite.length ? Math.max(...finite.map((box) => box.right)) : cx - input.size.width / 2 - gap;
  return { cx: rightmost + gap + input.size.width / 2, top };
}

/** Default spot for a root thread that has no stored anchor (older canvases). */
export function nextRootSpot(occupied: CanvasBox[], width: number, gap = BLOCK_GAP): SpotCandidate {
  const finite = occupied.filter(isFiniteBlocker);
  if (finite.length === 0) return { cx: 40 + width / 2, top: 40 };
  const right = Math.max(...finite.map((box) => box.right));
  const top = Math.min(...finite.map((box) => box.top));
  return { cx: right + gap * 2 + width / 2, top };
}
