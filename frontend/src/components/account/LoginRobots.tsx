import type { ReactNode } from "react";
import type { Mood } from "../../lib/lensRobot";

const ROUND = { strokeLinecap: "round", strokeLinejoin: "round" } as const;
const LINE = { stroke: "var(--mascot-line)", strokeWidth: 3.4, ...ROUND };
const EYE = { fill: "none", stroke: "var(--mascot-eye)", strokeWidth: 2.1, ...ROUND };
const shell = "var(--mascot-shell)";
const teal = "var(--mascot-teal)";
const gold = "var(--mascot-gold)";
const visor = "var(--mascot-visor)";

const dot = <ellipse rx="2.7" ry="3.5" fill="var(--mascot-eye)" />;
const smile = <path d="M-3.2 1.7Q0 -4.2 3.2 1.7" {...EYE} />;
const heart = <path d="M0 4.1C-5.4 .6 -4.8 -3.8 -2.2 -3.8C-.9 -3.8 0 -2.7 0 -1.9C0 -2.7 .9 -3.8 2.2 -3.8C4.8 -3.8 5.4 .6 0 4.1Z" fill="var(--mascot-heart)" />;
const droop = (
  <>
    <ellipse cy="1.5" rx="2.3" ry="2.6" fill="var(--mascot-eye)" />
    <path d="M-3.6 -2.2L2.6 -4.6" {...EYE} strokeWidth={1.7} />
  </>
);
const ring = <circle r="3.5" {...EYE} />;
const cross = <path d="M-2.7 -2.7L2.7 2.7M2.7 -2.7L-2.7 2.7" {...EYE} />;
const shut = <path d="M-3.2 .2Q0 3 3.2 .2" {...EYE} />;

/** Each mood's left and right eye. */
const EYES: Record<Mood, [ReactNode, ReactNode]> = {
  calm: [dot, dot],
  happy: [smile, smile],
  love: [heart, heart],
  sad: [droop, <g transform="scale(-1 1)">{droop}</g>],
  wow: [ring, ring],
  dizzy: [cross, cross],
  wink: [dot, smile],
  sleepy: [shut, shut],
};

/** The robot that carries the magnifying glass, drawn around its shoulder at 0,0. LoginScene moves
 *  the parts that have a `data-part`, and shows the eyes of one `data-mood` at a time. */
export function LensRobotFigure() {
  return (
    <g data-part="robot" className="pointer-events-auto">
      <ellipse data-part="shadow" cx="0" cy="55" rx="27" ry="4.5" fill="var(--mascot-line)" opacity="0.14" />
      <g data-part="arm">
        <path d="M46 0H69.5" stroke="var(--mascot-line)" strokeWidth="8" />
        <path d="M59 0H66" stroke={gold} strokeWidth="8" />
        <path d="M6 0H42" {...LINE} />
        <circle cx="46" cy="0" r="5.6" fill={shell} {...LINE} />
      </g>
      <g data-part="legA">
        <path d="M-10 28V48" fill="none" {...LINE} />
        <rect x="-19" y="46" width="15" height="8" rx="4" fill={teal} {...LINE} />
      </g>
      <g data-part="legB">
        <path d="M10 28V48" fill="none" {...LINE} />
        <rect x="4" y="46" width="15" height="8" rx="4" fill={teal} {...LINE} />
      </g>
      <g data-part="body">
        <g data-part="rest">
          <path d="M22 8Q33 12 31 22" fill="none" {...LINE} />
          <circle cx="31" cy="24" r="5.6" fill={shell} {...LINE} />
        </g>
        <path d="M0 -46V-54" {...LINE} />
        <circle cx="0" cy="-56" r="3.8" fill={gold} />
        <path d="M-20 -41V-10A20 6 0 0 0 20 -10V-41Z" fill={shell} {...LINE} />
        <ellipse cx="0" cy="-41" rx="20" ry="6" fill={teal} {...LINE} />
        <g data-part="face">
          <path d="M-14 -31Q0 -27.5 14 -31V-21.5Q0 -18 -14 -21.5Z" fill={visor} stroke={visor} strokeWidth="5" strokeLinejoin="round" />
          <g data-part="eyes">
            {Object.entries(EYES).map(([mood, [left, right]]) => (
              <g key={mood} data-mood={mood} style={{ display: mood === "calm" ? "inline" : "none" }}>
                <g transform="translate(-6.8 -24.6)">{left}</g>
                <g transform="translate(6.8 -24.6)">{right}</g>
              </g>
            ))}
          </g>
        </g>
        <rect x="-24" y="-3" width="48" height="33" rx="8" fill={shell} {...LINE} />
        <rect x="-17.5" y="3" width="35" height="6" rx="1.8" fill={teal} />
        {[12.5, 19.5].flatMap((y) => [-17.5, -5, 7.5].map((x) => (
          <rect key={`${x} ${y}`} x={x} y={y} width="10" height="4.6" rx="1.4" fill={x === -5 && y === 19.5 ? gold : "var(--mascot-cell)"} />
        )))}
      </g>
    </g>
  );
}

/** The mascot looking over the top edge of the login card, its hands on the edge. */
export function PeekingRobot() {
  const line = { ...LINE, strokeWidth: 3.6 };
  return (
    <svg data-peek aria-hidden="true" width="156" height="91" viewBox="0 0 96 56" className="block">
      {/* The inner svg cuts the head off level with the card's edge. */}
      <svg width="96" height="48" viewBox="0 0 96 48">
        <path d="M48 14V6" fill="none" {...line} />
        <circle cx="48" cy="5" r="3.8" fill={gold} />
        <path d="M25 21V56H71V21Z" fill={shell} {...line} />
        <ellipse cx="48" cy="21" rx="23" ry="7" fill={teal} {...line} />
        <path d="M34 32.3Q48 37.3 62 32.3V38.3Q48 43.3 34 38.3Z" fill={visor} stroke={visor} strokeWidth="5" strokeLinejoin="round" />
        <ellipse cx="41" cy="37.7" rx="2.9" ry="3.5" fill="var(--mascot-eye)" />
        <ellipse cx="55" cy="37.7" rx="2.9" ry="3.5" fill="var(--mascot-eye)" />
      </svg>
      <rect x="3" y="43" width="14" height="10" rx="5" fill={shell} {...line} />
      <rect x="79" y="43" width="14" height="10" rx="5" fill={shell} {...line} />
    </svg>
  );
}
