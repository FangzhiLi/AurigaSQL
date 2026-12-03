import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { BURST_MS, BubblePop, POP_MS, bubblesFor } from "./BubblePop";

describe("BubblePop", () => {
  it("passes the card through while idle", () => {
    expect(renderToStaticMarkup(<BubblePop popping={false}><i>card</i></BubblePop>)).toBe("<i>card</i>");
  });

  it("swells and pops the card while popping", () => {
    const html = renderToStaticMarkup(<BubblePop popping><i>card</i></BubblePop>);
    expect(html).toContain('class="confirm-pop pointer-events-none"');
    expect(html).toContain("<i>card</i>");
  });

  it("settles the card quickly and lets the bubbles fly on afterwards", () => {
    expect(POP_MS).toBeLessThanOrEqual(260);
    expect(BURST_MS).toBeGreaterThan(POP_MS + 200);
    expect(BURST_MS).toBeLessThanOrEqual(600);
  });
});

describe("bubblesFor", () => {
  const w = 600;
  const h = 200;
  const bubbles = bubblesFor(w, h);

  it("starts every bubble on the card's edge", () => {
    expect(bubbles.length).toBeGreaterThanOrEqual(20);
    expect(bubbles.length).toBeLessThanOrEqual(24);
    for (const b of bubbles) {
      const onEdge = Math.min(Math.abs(b.x), Math.abs(b.x - w), Math.abs(b.y), Math.abs(b.y - h)) < 0.5;
      expect(onEdge).toBe(true);
    }
  });

  it("sends each bubble a short way outwards, away from the card", () => {
    for (const b of bubbles) {
      const out = (b.x - w / 2) * b.dx + (b.y - h / 2) * b.dy;
      expect(out).toBeGreaterThan(0);
      expect(Math.hypot(b.dx, b.dy)).toBeGreaterThanOrEqual(24);
      expect(Math.hypot(b.dx, b.dy)).toBeLessThanOrEqual(72);
    }
  });

  it("keeps the bubbles small", () => {
    const sizes = bubbles.map((b) => b.size);
    expect(Math.min(...sizes)).toBeGreaterThanOrEqual(6);
    expect(Math.max(...sizes)).toBeLessThanOrEqual(14);
  });

  it("covers all four sides", () => {
    expect(bubbles.some((b) => b.y === 0)).toBe(true);
    expect(bubbles.some((b) => b.y === h)).toBe(true);
    expect(bubbles.some((b) => b.x === 0)).toBe(true);
    expect(bubbles.some((b) => b.x === w)).toBe(true);
  });
});
