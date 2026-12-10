import type { SVGProps } from "react";

const LINE = { stroke: "var(--mascot-line)", strokeWidth: 3.6, strokeLinecap: "round", strokeLinejoin: "round" } as const;

/** The robot looking over a result table; the gold cell is the answer it found. Colors are the
 *  --mascot-* tokens in index.css, with lighter lines in dark mode. */
export function AurigaMascotIcon(props: SVGProps<SVGSVGElement>) {
  return (
    <svg viewBox="0 0 96 96" aria-hidden="true" {...props}>
      <path d="M48 14V6" fill="none" {...LINE} />
      <circle cx="48" cy="5" r="3.8" fill="var(--mascot-gold)" />

      <path d="M25 21V51A23 7 0 0 0 71 51V21Z" fill="var(--mascot-shell)" {...LINE} />
      <ellipse cx="48" cy="21" rx="23" ry="7" fill="var(--mascot-teal)" {...LINE} />
      <path
        d="M34 32.3Q48 37.3 62 32.3V38.3Q48 43.3 34 38.3Z"
        fill="var(--mascot-visor)"
        stroke="var(--mascot-visor)"
        strokeWidth={5}
        strokeLinejoin="round"
      />
      <ellipse cx="41" cy="37.7" rx="2.9" ry="3.5" fill="var(--mascot-eye)" />
      <ellipse cx="55" cy="37.7" rx="2.9" ry="3.5" fill="var(--mascot-eye)" />

      <rect x="10" y="48" width="76" height="43" rx="10" fill="var(--mascot-shell)" {...LINE} />
      <rect x="17.5" y="55.5" width="61" height="8" rx="2.4" fill="var(--mascot-teal)" />
      <rect x="17.5" y="67" width="18.4" height="6.6" rx="2" fill="var(--mascot-cell)" />
      <rect x="38.8" y="67" width="18.4" height="6.6" rx="2" fill="var(--mascot-cell)" />
      <rect x="60.1" y="67" width="18.4" height="6.6" rx="2" fill="var(--mascot-cell)" />
      <rect x="17.5" y="77" width="18.4" height="6.6" rx="2" fill="var(--mascot-cell)" />
      <rect x="38.8" y="77" width="18.4" height="6.6" rx="2" fill="var(--mascot-gold)" />
      <rect x="60.1" y="77" width="18.4" height="6.6" rx="2" fill="var(--mascot-cell)" />

      <rect x="19" y="42.5" width="13" height="10.5" rx="5.2" fill="var(--mascot-shell)" {...LINE} />
      <rect x="64" y="42.5" width="13" height="10.5" rx="5.2" fill="var(--mascot-shell)" {...LINE} />
    </svg>
  );
}
