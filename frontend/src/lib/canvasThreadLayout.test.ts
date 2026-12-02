import { describe, expect, it } from "vitest";
import {
  composerSpot,
  followUpSpot,
  layoutCanvas,
  nextRootSpot,
  type CanvasBox,
  type LayoutCard,
  type LayoutThread,
  type ThreadAnchor,
} from "./canvasLayout";

const GAP = 48;

function card(id: string, height = 50, width = 320, extra: Partial<LayoutCard> = {}): LayoutCard {
  return { id, height, width, alignWidth: width, reserveWidth: width, ...extra };
}

function thread(id: string, heights: number[], parent?: LayoutThread["parent"]): LayoutThread {
  return { id, parent, gap: 50, cards: heights.map((h, i) => card(`${id}:n${i}`, h)) };
}

function overlaps(a: CanvasBox, b: CanvasBox) {
  return a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;
}

function expectNoOverlap(boxes: CanvasBox[]) {
  for (let i = 0; i < boxes.length; i++) {
    for (let j = i + 1; j < boxes.length; j++) {
      expect(overlaps(boxes[i], boxes[j]), `boxes ${i} and ${j} overlap`).toBe(false);
    }
  }
}

describe("layoutCanvas", () => {
  it("stacks a thread's cards on its axis with fixed gaps", () => {
    const result = layoutCanvas({ threads: [thread("a", [64, 43, 133])], anchors: { a: { cx: 200, top: 40 } } });
    expect(result.cards["a:n0"]).toEqual({ x: 40, y: 40 });
    expect(result.cards["a:n1"]).toEqual({ x: 40, y: 154 });
    expect(result.cards["a:n2"]).toEqual({ x: 40, y: 247 });
    expect(result.threads.a.box).toEqual({ left: 40, right: 360, top: 40, bottom: 380 });
  });

  it("centres wider cards on the axis", () => {
    const t: LayoutThread = { id: "a", gap: 50, cards: [card("a:q", 64), card("a:r", 133, 560)] };
    const result = layoutCanvas({ threads: [t], anchors: { a: { cx: 200, top: 0 } } });
    expect(result.cards["a:r"].x).toBe(-80);
  });

  it("never splits a thread that starts above another one", () => {
    // b's first card would clear a, but its later cards would not: the whole block moves.
    const threads = [thread("a", [64, 43, 43, 43, 133]), thread("b", [64, 43, 43])];
    const result = layoutCanvas({
      threads,
      anchors: { a: { cx: 200, top: 40 }, b: { cx: 190, top: -152 } },
    });
    const ys = ["b:n0", "b:n1", "b:n2"].map((id) => result.cards[id].y);
    expect(ys[1] - ys[0]).toBe(64 + 50);
    expect(ys[2] - ys[1]).toBe(43 + 50);
    expectNoOverlap(Object.values(result.threads).map((t) => t.box));
  });

  it("pushes a lower thread down while the upper one grows, and lets it return", () => {
    const anchors: Record<string, ThreadAnchor> = { a: { cx: 200, top: 0 }, b: { cx: 200, top: 400 } };
    const short = layoutCanvas({ threads: [thread("a", [100]), thread("b", [100])], anchors });
    expect(short.threads.b.top).toBe(400);
    const tall = layoutCanvas({ threads: [thread("a", [100, 500]), thread("b", [100])], anchors });
    expect(tall.threads.b.top).toBe(650 + GAP);
    expect(anchors.b).toEqual({ cx: 200, top: 400 });
    const back = layoutCanvas({ threads: [thread("a", [100]), thread("b", [100])], anchors });
    expect(back.threads.b.top).toBe(400);
  });

  it("ignores threads in other columns when pushing", () => {
    const result = layoutCanvas({
      threads: [thread("a", [100, 500]), thread("b", [100])],
      anchors: { a: { cx: 200, top: 0 }, b: { cx: 800, top: 100 } },
    });
    expect(result.threads.b.top).toBe(100);
  });

  it("uses the collapsed width of a tool group for collisions", () => {
    const group = card("a:g", 44, 320, { alignWidth: 320, reserveWidth: 704 });
    const a: LayoutThread = { id: "a", gap: 50, cards: [card("a:q", 64), group, card("a:v", 43)] };
    const result = layoutCanvas({
      threads: [a, thread("b", [100])],
      anchors: { a: { cx: 200, top: 0 }, b: { cx: 620, top: 100 } },
    });
    expect(result.threads.b.top).toBe(100);
    expect(result.threads.a.reserve.right).toBe(40 + 704);
  });

  it("keeps a follow-up level with the card it continues from, even when that card moves", () => {
    const parent = thread("p", [64, 43, 43]);
    const child = thread("c", [82, 43], { threadId: "p", cardId: "p:n2" });
    const anchors: Record<string, ThreadAnchor> = { p: { cx: 200, top: 0 }, c: { dx: 640, dy: 0 } };
    const before = layoutCanvas({ threads: [parent, child], anchors });
    expect(before.threads.c.top).toBe(before.cards["p:n2"].y);
    expect(before.threads.c.cx).toBe(840);
    // A card above the anchor expands: the anchor moves down and the follow-up with it.
    const grown = { ...parent, cards: [parent.cards[0], card("p:n1", 359), parent.cards[2]] };
    const after = layoutCanvas({ threads: [grown, child], anchors });
    expect(after.cards["p:n2"].y).toBe(before.cards["p:n2"].y + 316);
    expect(after.threads.c.top).toBe(after.cards["p:n2"].y);
  });

  it("stacks sibling follow-ups of one card instead of overlapping them", () => {
    const parent = thread("p", [64, 133]);
    const first = thread("c1", [82, 43, 133], { threadId: "p", cardId: "p:n1" });
    const second = thread("c2", [82, 43], { threadId: "p", cardId: "p:n1" });
    const result = layoutCanvas({
      threads: [parent, first, second],
      anchors: { p: { cx: 200, top: 0 }, c1: { dx: 640, dy: 0 }, c2: { dx: 640, dy: 0 } },
    });
    expect(result.threads.c2.top).toBe(result.threads.c1.box.bottom + GAP);
    expectNoOverlap(Object.values(result.threads).map((t) => t.box));
  });

  it("moves a pushed thread together with its follow-ups", () => {
    const threads = [
      thread("a", [100, 600]),
      thread("b", [100, 100]),
      thread("bc", [80], { threadId: "b", cardId: "b:n1" }),
    ];
    const anchors: Record<string, ThreadAnchor> = { a: { cx: 200, top: 0 }, b: { cx: 200, top: 400 }, bc: { dx: 640, dy: 0 } };
    const result = layoutCanvas({ threads, anchors });
    const pushedBy = result.threads.b.top - 400;
    expect(pushedBy).toBeGreaterThan(0);
    expect(result.threads.bc.top).toBe(result.cards["b:n1"].y);
  });

  it("pushes only the follow-up that hits another thread, not its parent", () => {
    // a's follow-up sits under b; b grows into it.
    const threads = [thread("a", [64, 43, 133]), thread("b", [64, 600]), thread("ac", [82, 43], { threadId: "a", cardId: "a:n2" })];
    const anchors: Record<string, ThreadAnchor> = { a: { cx: 200, top: 100 }, b: { cx: 840, top: 0 }, ac: { dx: 640, dy: 0 } };
    const result = layoutCanvas({ threads, anchors });
    expect(result.threads.a.top).toBe(100);
    expect(result.threads.ac.top).toBe(result.threads.b.box.bottom + GAP);
    expectNoOverlap(Object.values(result.threads).map((t) => t.box));
  });

  it("lets a running thread push the threads below once per step, not once per card", () => {
    const running = (heights: number[]): LayoutThread => ({ ...thread("a", heights), growthStep: 320 });
    const anchors: Record<string, ThreadAnchor> = { a: { cx: 200, top: 0 }, b: { cx: 200, top: 600 } };
    const below = (heights: number[]) => layoutCanvas({ threads: [running(heights), thread("b", [100])], anchors }).threads.b.top;
    // 100 tall + slack fits the first step (320): b stays.
    expect(below([100])).toBe(600);
    // 350 tall: the second step (640) reaches b, which moves once.
    expect(below([100, 200])).toBe(640 + GAP);
    // 420 tall: still inside the second step, so b does not move again.
    expect(below([100, 200, 20])).toBe(640 + GAP);
    // Finished (no step): b goes back to where the content alone puts it.
    expect(layoutCanvas({ threads: [thread("a", [100, 200, 20]), thread("b", [100])], anchors }).threads.b.top).toBe(600);
  });

  it("pushes an open question box out of a growing thread's way", () => {
    const result = layoutCanvas({
      threads: [thread("a", [100, 500])],
      anchors: { a: { cx: 200, top: 0 } },
      obstacles: [{ id: "draft", box: { left: 20, right: 380, top: 300, bottom: 478 } }],
    });
    expect(result.obstacles.draft.top).toBe(650 + GAP);
  });

  it("gives the same result whatever order the threads arrive in", () => {
    const threads = [thread("a", [100, 300]), thread("b", [100]), thread("c", [200], { threadId: "a", cardId: "a:n1" })];
    const anchors: Record<string, ThreadAnchor> = { a: { cx: 200, top: 0 }, b: { cx: 300, top: 200 }, c: { dx: 640, dy: 0 } };
    const one = layoutCanvas({ threads, anchors });
    const two = layoutCanvas({ threads: [threads[2], threads[1], threads[0]], anchors });
    expect(two).toEqual(one);
  });

  it("does not move existing threads when a new one is added", () => {
    const anchors: Record<string, ThreadAnchor> = { a: { cx: 200, top: 0 }, b: { cx: 900, top: 0 } };
    const before = layoutCanvas({ threads: [thread("a", [100, 200]), thread("b", [100])], anchors });
    const after = layoutCanvas({
      threads: [thread("a", [100, 200]), thread("b", [100]), thread("n", [64])],
      anchors: { ...anchors, n: { cx: 1600, top: 0 } },
    });
    expect(after.threads.a).toEqual(before.threads.a);
    expect(after.threads.b).toEqual(before.threads.b);
  });

  it("skips threads without an anchor", () => {
    const result = layoutCanvas({ threads: [thread("a", [100]), thread("b", [100])], anchors: { a: { cx: 200, top: 0 } } });
    expect(Object.keys(result.threads)).toEqual(["a"]);
    expect(result.cards["b:n0"]).toBeUndefined();
  });
});

describe("followUpSpot", () => {
  const size = { width: 560, height: 270 };
  const parentReserve = { left: -80, right: 480, top: 0, bottom: 700 };

  it("sits level with the card, to the right of the parent thread", () => {
    expect(followUpSpot({ parentReserve, anchorTop: 526, siblingBoxes: [], size, occupied: [parentReserve] })).toEqual({
      cx: 480 + 80 + 280,
      top: 526,
    });
  });

  it("goes under its siblings", () => {
    const sibling = { left: 560, right: 1120, top: 526, bottom: 1100 };
    const spot = followUpSpot({ parentReserve, anchorTop: 526, siblingBoxes: [sibling], size, occupied: [parentReserve, sibling] });
    expect(spot).toEqual({ cx: 840, top: 1100 + GAP });
  });

  it("goes down the first column rather than drawing its connector across an unrelated thread", () => {
    // Another thread's follow-ups fill the first column far below the card, across the connector's way.
    const unrelated = { left: 560, right: 1120, top: 0, bottom: 2400 };
    const spot = followUpSpot({ parentReserve, anchorTop: 1468, siblingBoxes: [], size, occupied: [parentReserve, unrelated] });
    expect(spot).toEqual({ cx: 840, top: 2400 + GAP });
  });

  it("uses the next column when its connector's way there is clear", () => {
    // Something below the connector band blocks the first column for a long way.
    const below = { left: 560, right: 1120, top: 526 + 100, bottom: 1400 };
    const spot = followUpSpot({ parentReserve, anchorTop: 526, siblingBoxes: [], size, occupied: [parentReserve, below] });
    expect(spot).toEqual({ cx: 840 + 640, top: 526 });
  });

  it("never goes further than the next column", () => {
    const wall = { left: 560, right: 2600, top: 600, bottom: 3000 };
    const spot = followUpSpot({ parentReserve, anchorTop: 526, siblingBoxes: [], size, occupied: [parentReserve, wall] });
    expect(spot.cx).toBe(840);
  });

  it("slides down a little to clear a small obstacle", () => {
    const small = { left: 600, right: 1000, top: 400, bottom: 560 };
    const spot = followUpSpot({ parentReserve, anchorTop: 526, siblingBoxes: [], size, occupied: [parentReserve, small] });
    expect(spot).toEqual({ cx: 840, top: 560 + GAP });
  });
});

describe("composerSpot", () => {
  const size = { width: 560, height: 178 };

  it("uses the preferred spot when it is free", () => {
    expect(composerSpot({ preferred: { cx: 800, top: 200 }, size, occupied: [] })).toEqual({ cx: 800, top: 200 });
  });

  it("takes the nearest free spot off a thread that covers the preferred one", () => {
    const busy = { left: 600, right: 1000, top: 0, bottom: 900 };
    const spot = composerSpot({ preferred: { cx: 800, top: 200 }, size, occupied: [busy] });
    const box = { left: spot.cx - 280, right: spot.cx + 280, top: spot.top, bottom: spot.top + 178 };
    const clear = box.right + GAP <= busy.left || box.left >= busy.right + GAP || box.bottom + GAP <= busy.top || box.top >= busy.bottom + GAP;
    expect(clear).toBe(true);
    // Two half-steps (304px each) away at most.
    expect(Math.hypot((spot.cx - 800) / 304, (spot.top - 200) / 113)).toBeLessThanOrEqual(2.01);
  });

  it("prefers a free spot inside the visible area", () => {
    const busy = { left: 600, right: 1000, top: 0, bottom: 900 };
    // The view is the right part of the canvas, so the free spot on the left is out of view.
    const within = { left: 500, right: 2200, top: 0, bottom: 1000 };
    const spot = composerSpot({ preferred: { cx: 800, top: 200 }, size, occupied: [busy], within });
    expect(spot.cx - 280).toBeGreaterThanOrEqual(within.left);
    expect(spot.cx + 280).toBeLessThanOrEqual(within.right);
  });
});

describe("nextRootSpot", () => {
  it("starts at the top left of an empty canvas", () => {
    expect(nextRootSpot([], 560)).toEqual({ cx: 320, top: 40 });
  });

  it("goes to the right of everything, level with the top", () => {
    expect(nextRootSpot([{ left: -80, right: 480, top: 40, bottom: 700 }], 560)).toEqual({ cx: 480 + 96 + 280, top: 40 });
  });
});
