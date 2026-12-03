import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

/** How long the card swells and pops before it settles into its one-line state. */
export const POP_MS = 240;
/** How long the bubbles fly on after the card is gone (they live outside the card, see burstAt). */
export const BURST_MS = 560;
const BUBBLE_DELAY_MS = 60; // the bubbles leave as the card stops swelling

export function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** idle → popping (the card bursts) → popped (settled until the server's status arrives).
 *  `run` plays the pop alongside the answer, or before it with `afterPop` (for an answer that
 *  removes the card at once); on an error the card comes back. */
export function usePopDismiss() {
  const [phase, setPhase] = useState<"idle" | "popping" | "popped">("idle");
  const run = async (answer: () => Promise<string | null>, afterPop = false): Promise<string | null> => {
    const animate = !prefersReducedMotion();
    if (animate) setPhase("popping");
    let error: string | null;
    if (afterPop) {
      // Settle as soon as the pop ends; the card comes back only if the answer fails.
      if (animate) await wait(POP_MS);
      setPhase("popped");
      error = await answer();
    } else {
      [error] = await Promise.all([answer(), animate ? wait(POP_MS) : Promise.resolve()]);
    }
    setPhase(error ? "idle" : "popped");
    return error;
  };
  return { phase, run };
}

const BUBBLE_COUNT = 16;

export type Bubble = { x: number; y: number; size: number; dx: number; dy: number; delay: number };

/** A few small bubbles spread along the edge of a w×h card, each drifting a short way out from it. */
export function bubblesFor(w: number, h: number): Bubble[] {
  const perimeter = 2 * (w + h);
  const reach = Math.min(1, Math.max(0.5, w / 560));
  return Array.from({ length: BUBBLE_COUNT }, (_, i) => {
    const s = ((i + 0.5) / BUBBLE_COUNT) * perimeter;
    const [x, y] = s < w ? [s, 0]
      : s < w + h ? [w, s - w]
      : s < 2 * w + h ? [w - (s - w - h), h]
      : [0, h - (s - 2 * w - h)];
    // Outwards from the centre, measured in half-widths so the short sides send bubbles sideways.
    const ux = (x - w / 2) / (w / 2);
    const uy = (y - h / 2) / (h / 2);
    const len = Math.hypot(ux, uy) || 1;
    const dist = (25 + ((i * 17) % 46)) * reach;
    return {
      x, y,
      size: 6 + ((i * 5) % 9),
      dx: Math.round((ux / len) * dist),
      dy: Math.round((uy / len) * dist),
      delay: BUBBLE_DELAY_MS + ((i * 37) % 60),
    };
  });
}

/** Plays the burst over a card's on-screen box: an expanding ring and bubbles flying out. The
 *  layer sits on the page, not in the card, so it keeps playing after the card has settled. */
export function burstAt(rect: DOMRect): void {
  const layer = document.createElement("div");
  layer.className = "bubble-layer";
  layer.setAttribute("aria-hidden", "true");
  Object.assign(layer.style, {
    left: `${rect.left}px`, top: `${rect.top}px`, width: `${rect.width}px`, height: `${rect.height}px`,
  });
  const ring = document.createElement("div");
  ring.className = "burst-ring";
  layer.appendChild(ring);
  for (const b of bubblesFor(rect.width, rect.height)) {
    const bubble = document.createElement("span");
    bubble.className = "burst-bubble";
    bubble.style.cssText = `left:${b.x}px;top:${b.y}px;width:${b.size}px;height:${b.size}px;`
      + `--dx:${b.dx}px;--dy:${b.dy}px;animation-delay:${b.delay}ms`;
    layer.appendChild(bubble);
  }
  document.body.appendChild(layer);
  window.setTimeout(() => layer.remove(), BURST_MS);
}

/** Wraps a confirm card; while `popping` the card swells and pops, and bubbles burst from its edge. */
export function BubblePop({ popping, children }: { popping: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (popping && ref.current && !prefersReducedMotion()) burstAt(ref.current.getBoundingClientRect());
  }, [popping]);
  if (!popping) return <>{children}</>;
  return (
    <div ref={ref} className="confirm-pop pointer-events-none" aria-hidden>
      {children}
    </div>
  );
}
