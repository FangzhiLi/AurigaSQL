import { useState, type CSSProperties, type ReactNode } from "react";

/** How long the card pops before it settles into its one-line state. */
export const POP_MS = 420;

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

const BUBBLES = Array.from({ length: 18 }, (_, i) => {
  const angle = (i / 18) * Math.PI * 2 + (i % 3) * 0.2;
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return {
    left: `${50 + cos * 44}%`,
    top: `${50 + sin * 40}%`,
    size: 5 + ((i * 7) % 8),
    dx: `${Math.round(cos * (28 + (i % 4) * 10))}px`,
    dy: `${Math.round(sin * (22 + (i % 3) * 10))}px`,
  };
});

/** Wraps a confirm card; while `popping` the card swells, bursts into bubbles and fades. */
export function BubblePop({ popping, children }: { popping: boolean; children: ReactNode }) {
  if (!popping) return <>{children}</>;
  return (
    <div className="relative" aria-hidden>
      <div className="confirm-pop pointer-events-none">{children}</div>
      <div className="pointer-events-none absolute inset-0">
        {BUBBLES.map((b, i) => (
          <span
            key={i}
            className="bubble-burst absolute rounded-full border-[1.5px] border-accent/70 bg-accent/10"
            style={{ left: b.left, top: b.top, width: b.size, height: b.size, "--dx": b.dx, "--dy": b.dy } as CSSProperties}
          />
        ))}
      </div>
    </div>
  );
}
