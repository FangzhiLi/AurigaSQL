import { useEffect, useRef, type ReactNode } from "react";
import { cn } from "../../lib/cn";
import { LENS_RADIUS, LensRobot, type Box, type LensWorld, type Mood } from "../../lib/lensRobot";
import { HomeBackdrop } from "./HomeBackdrop";
import { LensRobotFigure, PeekingRobot } from "./LoginRobots";

/** Below this width there is no room to walk beside the card, so the robot with the glass stays away. */
const ROAM_WIDTH = 640;
const ZOOM = 1.2;
/** How long the glass takes to open over the whole page, in seconds. */
const OPENING = 1.05;
const TYPING_PAUSE = 2200;

const boxOf = (target: Element | Range): Box => {
  const { left, top, width, height } = target.getBoundingClientRect();
  return { x: left, y: top, w: width, h: height };
};

/** Where the words are in this element, leaving out what isn't showing. */
function wordsIn(root: Element): Box[] {
  const boxes: Box[] = [];
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const shown = node.parentElement?.checkVisibility?.({ opacityProperty: true, visibilityProperty: true }) ?? true;
    if (!shown || !node.textContent?.trim()) continue;
    range.selectNodeContents(node);
    const box = boxOf(range);
    if (box.w > 4) boxes.push(box);
  }
  return boxes;
}

/** Runs the robot and draws it every frame, straight to the page: React stays out of the way.
 *  Returns what the page needs to tell it, and `stop`. */
function animate(root: HTMLElement, onGone: () => void) {
  const part = {} as Record<string, HTMLElement | SVGElement>;
  root.querySelectorAll<HTMLElement>("[data-part]").forEach((el) => { part[el.dataset.part!] = el; });
  const eyes = {} as Record<Mood, SVGElement>;
  root.querySelectorAll<SVGElement>("[data-mood]").forEach((el) => { eyes[el.dataset.mood as Mood] = el; });
  const still = window.matchMedia("(prefers-reduced-motion: reduce)");
  const robot = new LensRobot();

  let zoom = ZOOM;
  let leaving = false;
  let open = 0; // 0: only the glass is clear, 1: the whole page is
  let shownMood: Mood = "calm";
  let blink: { to: Mood; at: number } | null = null;
  const began = performance.now();

  const world = (): LensWorld => ({
    w: root.clientWidth,
    h: root.clientHeight,
    // The "SQL" in the big title.
    start: () => {
      const { x, y, w, h } = wordsIn(part.zoomed.querySelector("h1")!).at(-1)!;
      return { x: x + w / 2, y: y + h / 2 };
    },
    blocks: () => ["[data-card]", "[data-peek]"].map((name) => boxOf(root.querySelector(name)!)),
    // Measured in the copy under the glass, which is enlarged around the middle of the glass.
    text: () => wordsIn(part.zoomed).map((box) => ({
      x: robot.lens.x + (box.x - robot.lens.x) / zoom,
      y: robot.lens.y + (box.y - robot.lens.y) / zoom,
      w: box.w / zoom,
      h: box.h / zoom,
    })),
  });

  const set = (name: string, transform: string) => part[name].setAttribute("transform", transform);

  function drawFace(now: number) {
    const mood = leaving ? "love" : robot.moodAt(now);
    if (mood !== shownMood && !blink) blink = { to: mood, at: now };
    // The eyes shut for a moment when the mood changes, and the calm face blinks now and then.
    let lid = !still.matches && shownMood === "calm" && ((now - began) / 1000) % 3.7 < 0.13 ? 0.12 : 1;
    if (blink) {
      const through = (now - blink.at) / 170;
      if (through >= 0.5 && shownMood !== blink.to) {
        eyes[shownMood].style.display = "none";
        eyes[blink.to].style.display = "inline";
        shownMood = blink.to;
      }
      lid = Math.max(0.08, Math.abs(1 - 2 * through));
      if (through >= 1) {
        lid = 1;
        blink = null;
      }
    }
    set("eyes", `translate(0 ${-24.6 * (1 - lid)}) scale(1 ${lid})`);
  }

  function drawRobot(now: number) {
    const { x, y } = robot.at!;
    const held = robot.mode === "drag";
    const side = Math.cos(robot.angle);
    const pace = Math.min(1, robot.moving);
    const trail = Math.max(-34, Math.min(34, -robot.swing));
    const leg = Math.sin(robot.stride) * 27 * pace;
    set("robot", `translate(${x} ${y})`);
    set("arm", `translate(0 ${6 + robot.bob}) rotate(${(robot.angle * 180) / Math.PI})`);
    set("legA", `rotate(${held ? trail : leg} -10 28)`);
    set("legB", `rotate(${held ? trail * 0.8 : -leg} 10 28)`);
    set("body", `translate(0 ${robot.bob}) rotate(${held ? trail * 0.18 : side * 2 * pace} 0 28)`);
    set("rest", `scale(${side > 0 ? -1 : 1} 1)`);
    set("face", `translate(${side * 3.4} ${Math.sin(robot.angle) * 1.4})`);
    part.shadow.style.visibility = held ? "hidden" : "";
    part.robot.style.cursor = part.glass.style.cursor = held ? "grabbing" : "grab";
    const shownFor = now - began;
    part.hint.style.transform = `translate(${x}px, ${y + 66}px) translateX(-50%)`;
    part.hint.style.opacity = !robot.met && !leaving && shownFor > 1000 && shownFor < 9000 ? "1" : "0";
    drawFace(now);
  }

  function frame(now: number, dt: number) {
    const w = root.clientWidth;
    const roams = w >= ROAM_WIDTH;
    part.scene.style.visibility = roams ? "visible" : "hidden";
    if (roams) {
      robot.advance(now, dt, world(), still.matches || leaving);
      drawRobot(now);
    }
    if (leaving) open = still.matches ? 1 : Math.min(1, open + dt / OPENING);
    const grow = open * open * (3 - 2 * open);
    const rest = roams ? LENS_RADIUS : 0;
    const radius = rest + (Math.hypot(w, root.clientHeight) * 1.05 - rest) * grow * grow;
    const { x, y } = roams ? robot.lens : { x: w / 2, y: root.clientHeight / 2 };
    zoom = 1 + (ZOOM - 1) * (1 - Math.min(1, open * 5));
    part.clear.style.clipPath = `circle(${roams ? radius : 0}px at ${x}px ${y}px)`;
    part.zoomed.style.transformOrigin = `${x}px ${y}px`;
    part.zoomed.style.transform = `scale(${zoom})`;
    set("ring", `translate(${x} ${y})`);
    for (const [name, extra] of [["glow", 5], ["glass", 0], ["rim", 0], ["shine", -3.2]] as const) {
      part[name].setAttribute("r", String(Math.max(0, radius + extra)));
    }
    if (!leaving) return;

    // The glass opens over the blurred page, and what shows through is the real one.
    const hole = `radial-gradient(circle at ${x}px ${y}px, transparent ${Math.max(0, radius - 1)}px, #000 ${radius}px)`;
    part.blurred.style.maskImage = hole;
    part.clear.style.opacity = String(Math.max(0, 1 - open * 5));
    part.ring.style.opacity = String(Math.max(0, 1 - open * 1.3));
    part.robot.style.opacity = String(Math.max(0, 1 - open * 2.4));
    if (open === 1) {
      stop();
      onGone();
    }
  }

  let last = began;
  let request = requestAnimationFrame(function loop(now) {
    request = requestAnimationFrame(loop);
    frame(now, Math.min(0.05, Math.max(0, now - last) / 1000));
    last = now;
  });

  const down = (event: PointerEvent) => {
    if (leaving || event.button !== 0 || !event.isPrimary) return;
    event.preventDefault();
    robot.grab({ x: event.clientX, y: event.clientY }, performance.now());
  };
  const move = (event: PointerEvent) => {
    if (event.isPrimary) robot.pull({ x: event.clientX, y: event.clientY }, { w: root.clientWidth, h: root.clientHeight });
  };
  const up = (event: PointerEvent) => { if (event.isPrimary) robot.drop(performance.now()); };
  const greet = () => { if (robot.mode !== "drag") robot.show("love", performance.now() + 1300); };
  const grips = [part.robot, part.glass];
  grips.forEach((el) => el.addEventListener("pointerdown", down as EventListener));
  part.robot.addEventListener("pointerenter", greet);
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
  window.addEventListener("pointercancel", up);

  function stop() {
    cancelAnimationFrame(request);
    grips.forEach((el) => el.removeEventListener("pointerdown", down as EventListener));
    part.robot.removeEventListener("pointerenter", greet);
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    window.removeEventListener("pointercancel", up);
  }

  return {
    stop,
    typing: () => robot.hush(performance.now() + TYPING_PAUSE),
    leave: () => { leaving = true; },
  };
}

/** The login page: the home page out of focus, a card in front of it, and a robot that carries a
 *  magnifying glass over the page. When `leaving`, the glass opens until the page under this one
 *  shows, then `onGone` is called. */
export function LoginScene({ leaving, onGone, children }: { leaving: boolean; onGone: () => void; children: ReactNode }) {
  const rootRef = useRef<HTMLElement | null>(null);
  const runningRef = useRef<ReturnType<typeof animate> | null>(null);
  const onGoneRef = useRef(onGone);
  onGoneRef.current = onGone;

  useEffect(() => {
    const running = animate(rootRef.current!, () => onGoneRef.current());
    runningRef.current = running;
    return running.stop;
  }, []);
  useEffect(() => {
    if (leaving) runningRef.current?.leave();
  }, [leaving]);

  return (
    <main ref={rootRef} inert={leaving} className="login-page fixed inset-0 z-50 overflow-hidden text-ink">
      <div data-part="blurred" aria-hidden="true" className="absolute inset-0 overflow-hidden bg-canvas">
        <div className="absolute inset-0 scale-[1.03] blur-[12px] saturate-[1.25]"><HomeBackdrop /></div>
        <div className="login-veil absolute inset-0" />
      </div>

      <div aria-hidden="true" className="pointer-events-none absolute inset-0 select-none overflow-hidden">
        <div data-part="clear" className="absolute inset-0 bg-canvas [clip-path:circle(0)]">
          <div data-part="zoomed" className="absolute inset-0"><HomeBackdrop /></div>
        </div>
        <div data-part="scene" className="invisible absolute inset-0">
          <svg width="100%" height="100%" className="absolute inset-0 touch-none overflow-visible">
            <defs>
              <radialGradient id="login-lens" cx="32%" cy="26%" r="80%">
                <stop offset="0" stopColor="#fff" stopOpacity="var(--login-shine)" />
                <stop offset=".35" stopColor="#fff" stopOpacity="0" />
                <stop offset=".8" stopColor="var(--mascot-teal)" stopOpacity="0" />
                <stop offset="1" stopColor="var(--mascot-teal)" stopOpacity=".2" />
              </radialGradient>
            </defs>
            <g data-part="ring">
              <circle data-part="glow" fill="none" stroke="var(--mascot-line)" strokeOpacity="0.07" strokeWidth="6" />
              <circle data-part="glass" fill="url(#login-lens)" className="pointer-events-auto" />
              <circle data-part="rim" fill="none" stroke="var(--mascot-line)" strokeWidth="5" />
              <circle data-part="shine" fill="none" stroke="var(--mascot-eye)" strokeWidth="1.3" />
            </g>
            <LensRobotFigure />
          </svg>
          <div data-part="hint" className="absolute left-0 top-0 whitespace-nowrap rounded-full bg-accent px-[11px] py-1.5 text-[12px] font-semibold leading-none text-accent-ink opacity-0 transition-opacity duration-300">
            Drag me
          </div>
        </div>
      </div>

      <div
        onInput={() => runningRef.current?.typing()}
        className={cn(
          "pointer-events-none absolute inset-0 overflow-y-auto transition duration-500 ease-out",
          leaving && "scale-[1.03] opacity-0",
        )}
      >
        <div className="flex min-h-full items-center justify-center px-5 py-24">
          <div className="pointer-events-auto relative w-full max-w-[400px]">
            <div className="absolute inset-x-0 bottom-full z-10 -mb-[13px] flex justify-center"><PeekingRobot /></div>
            <div data-card className="login-card rounded-[26px] px-8 pb-8 pt-[38px]">{children}</div>
          </div>
        </div>
      </div>
    </main>
  );
}
