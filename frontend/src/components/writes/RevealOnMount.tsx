import { useEffect, useRef, type ReactNode } from "react";

/** Scrolls its content into view once, when it first appears (a confirm card that showed up
 *  above the fold after a click further down). */
export function RevealOnMount({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  }, []);
  return <div ref={ref}>{children}</div>;
}
