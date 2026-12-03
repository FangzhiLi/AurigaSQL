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
// Threads that overlap after content grows are pushed down for display only,
// one thread (with its follow-ups) at a time; the stored anchors never change
// unless the user drags.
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
  /**
   * Set while the thread is running: towards others it counts as taller,
   * rounded up to the next multiple of this step (after some slack), so the
   * threads below are pushed once per step instead of once per new card.
   */
  growthStep?: number;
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
/** Slack kept below a running thread before its stepped height is rounded up. */
export const GROWTH_SLACK = 160;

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
  const contentBottom = Math.max(0, cursor - thread.gap);
  const step = thread.growthStep;
  const bottom = step && step > 0 ? Math.ceil((contentBottom + GROWTH_SLACK) / step) * step : contentBottom;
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
  const siblingRank = new Map<string, number>();
  children.forEach((list, parentId) => {
    const parentCards = byId.get(parentId)!.cards.map((card) => card.id);
    list.sort((a, b) => {
      const ai = parentCards.indexOf(a.parent!.cardId);
      const bi = parentCards.indexOf(b.parent!.cardId);
      return ai - bi || order.get(a.id)! - order.get(b.id)!;
    });
    list.forEach((thread, index) => siblingRank.set(thread.id, index));
  });

  // Each thread is placed on its own, highest first. A follow-up becomes
  // placeable once its parent is placed, at its offset from the parent's
  // final position, so it moves with its parent; but pushing a follow-up
  // never moves its parent or anything else that it did not hit.
  type Item =
    | { kind: "thread"; thread: LayoutThread; cx: number; top: number; rank: number }
    | { kind: "obstacle"; obstacle: LayoutObstacle; cx: number; top: number; rank: number };
  const ready: Item[] = [
    ...roots.map((thread) => {
      const anchor = input.anchors[thread.id] as RootAnchor;
      return { kind: "thread" as const, thread, cx: anchor.cx, top: anchor.top, rank: order.get(thread.id)! };
    }),
    ...(input.obstacles ?? []).map((obstacle, index) => ({
      kind: "obstacle" as const,
      obstacle,
      cx: (obstacle.box.left + obstacle.box.right) / 2,
      top: obstacle.box.top,
      rank: input.threads.length + index,
    })),
  ];
  const before = (a: Item, b: Item) => a.top - b.top || a.cx - b.cx || a.rank - b.rank;

  const result: CanvasLayoutResult = { cards: {}, threads: {}, obstacles: {} };
  const placed: CanvasBox[] = [];
  while (ready.length > 0) {
    let next = 0;
    for (let i = 1; i < ready.length; i++) if (before(ready[i], ready[next]) < 0) next = i;
    const item = ready.splice(next, 1)[0];

    if (item.kind === "obstacle") {
      const dy = pushDown([item.obstacle.box], placed, gap);
      const box = shiftBox(item.obstacle.box, 0, dy);
      result.obstacles[item.obstacle.id] = box;
      placed.push(box);
      continue;
    }

    const rel = relative.get(item.thread.id)!;
    const dy = pushDown([shiftBox(rel.box, item.cx, item.top)], placed, gap);
    const top = item.top + dy;
    const placement: ThreadPlacement = {
      cx: item.cx,
      top,
      box: shiftBox(rel.box, item.cx, top),
      reserve: shiftBox(rel.reserve, item.cx, top),
    };
    result.threads[item.thread.id] = placement;
    placed.push(placement.box);
    rel.cards.forEach((card) => {
      result.cards[card.id] = { x: item.cx + card.x, y: top + card.y };
    });

    (children.get(item.thread.id) ?? []).forEach((child) => {
      const anchor = input.anchors[child.id]!;
      const rank = siblingRank.get(child.id) ?? 0;
      if (isRootAnchor(anchor)) {
        ready.push({ kind: "thread", thread: child, cx: anchor.cx, top: anchor.top, rank });
        return;
      }
      const anchorTop = rel.cardTop.get(child.parent!.cardId) ?? 0;
      ready.push({ kind: "thread", thread: child, cx: item.cx + anchor.dx, top: top + anchorTop + anchor.dy, rank });
    });
  }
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

/** Whether a horizontal band of the canvas is free of every occupied box. */
function bandIsClear(left: number, right: number, top: number, bottom: number, occupied: CanvasBox[]) {
  return occupied.every(
    (box) => !isFiniteBlocker(box) || !rangesOverlap(left, right, box.left, box.right) || !rangesOverlap(top, bottom, box.top, box.bottom),
  );
}

/** Height of the band a follow-up connector runs through, from the card's top. */
export const CONNECTOR_BAND = 44;

/**
 * Where a follow-up of a card goes, best first: level with the card, right of
 * the parent thread; under its siblings; a short slide down; the next column
 * over, level with the card, but only if the connector's way there is clear;
 * otherwise further down the first column. It never jumps several columns
 * away (a long connector across other threads is harder to read), and never
 * slides far down unless nothing nearer is free.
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
  const firstCx = input.parentReserve.right + FOLLOW_UP_GAP_X + input.size.width / 2;
  const secondCx = firstCx + input.size.width + FOLLOW_UP_GAP_X;
  const candidates: SpotCandidate[] = [{ cx: firstCx, top: input.anchorTop }];
  if (input.siblingBoxes.length) {
    candidates.push({ cx: firstCx, top: Math.max(...input.siblingBoxes.map((box) => box.bottom)) + gap });
  }
  const slid = firstFreeTop(input.anchorTop, input.size, firstCx, input.occupied, gap);
  if (slid - input.anchorTop <= FOLLOW_UP_MAX_SLIDE) candidates.push({ cx: firstCx, top: slid });
  const corridorClear = bandIsClear(
    input.parentReserve.right,
    secondCx - input.size.width / 2,
    input.anchorTop,
    input.anchorTop + CONNECTOR_BAND,
    input.occupied,
  );
  if (corridorClear) candidates.push({ cx: secondCx, top: input.anchorTop });
  return findFreeSpot(candidates, input.size, input.occupied, gap) ?? { cx: firstCx, top: slid };
}

/**
 * Where a new question box goes: the free spot nearest the preferred one
 * (usually the middle of the view), searched on a fine grid, preferring spots
 * inside `within` (the visible area) when given; else to the right of
 * everything.
 */
export function composerSpot(input: {
  preferred: SpotCandidate;
  size: { width: number; height: number };
  occupied: CanvasBox[];
  within?: CanvasBox;
  gap?: number;
}): SpotCandidate {
  const gap = input.gap ?? BLOCK_GAP;
  const stepX = (input.size.width + gap) / 2;
  const stepY = (input.size.height + gap) / 2;
  const { cx, top } = input.preferred;
  const inside = (spot: SpotCandidate) =>
    !input.within ||
    (spot.cx - input.size.width / 2 >= input.within.left &&
      spot.cx + input.size.width / 2 <= input.within.right &&
      spot.top >= input.within.top &&
      spot.top + input.size.height <= input.within.bottom);
  const candidates: Array<SpotCandidate & { score: number }> = [];
  const RADIUS = 12;
  for (let i = -RADIUS; i <= RADIUS; i++) {
    for (let j = -RADIUS; j <= RADIUS; j++) {
      const spot = { cx: cx + i * stepX, top: top + j * stepY };
      // Distance in steps; spots outside the visible area come after every spot inside it.
      const score = Math.hypot(i, j) + (inside(spot) ? 0 : 1000);
      candidates.push({ ...spot, score });
    }
  }
  candidates.sort((a, b) => a.score - b.score);
  const found = findFreeSpot(candidates, input.size, input.occupied, gap);
  if (found) return { cx: found.cx, top: found.top };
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
