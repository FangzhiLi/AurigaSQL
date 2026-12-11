/** The robot on the login page that carries a magnifying glass over the blurred home page.
 *  This is only where it is and how it feels; LoginScene draws it. */

export type Point = { x: number; y: number };
export type Box = Point & { w: number; h: number };
export type Mood = "calm" | "happy" | "love" | "sad" | "wow" | "dizzy" | "wink" | "sleepy";

export type LensWorld = {
  w: number;
  h: number;
  /** Where the glass is first held. */
  start: () => Point;
  /** What to walk around: the card first, then what sits on top of it. */
  blocks: () => Box[];
  /** Words on the page worth a look. */
  text: () => Box[];
};

export const LENS_RADIUS = 58;
/** From the robot's shoulder to the middle of the glass. */
const REACH = 70 + LENS_RADIUS;
const SPEED = 95; // px a second
/** Which way it can hold the glass, in radians, in the order it would rather. */
const AIMS_RIGHT = [-0.7, -0.25, 0.25, -2.45, -2.9];
const AIMS_LEFT = [-2.45, -2.9, -3.4, -0.7, -0.25];
/** The room its body needs: half its width, and its height above and below the shoulder. */
const SIDE = 34;
const ABOVE = 66;
const BELOW = 60;
/** How close it walks past a block. It stops further away, so there is always a way back out. */
const PASS_X = 26;
const PASS_Y = 50;
const STOP_Y = 54;
/** How far out from the card it turns a corner. */
const CORNER = 62;

const near = (box: Box, x: number, y: number, mx: number, my: number) =>
  x > box.x - mx && x < box.x + box.w + mx && y > box.y - my && y < box.y + box.h + my;
const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(high, value));
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);

type Goal = Point & { aim: number; onText: boolean };

/** The shortest way that goes around the blocks, or straight there when they leave no room. */
function route(from: Point, to: Point, blocks: Box[], w: number, h: number): Point[] {
  if (!blocks.length) return [to];
  const blocked = (a: Point, b: Point) => {
    for (let i = 1; i < 30; i++) {
      const x = a.x + ((b.x - a.x) * i) / 30;
      const y = a.y + ((b.y - a.y) * i) / 30;
      if (blocks.some((box) => near(box, x, y, PASS_X, PASS_Y))) return true;
    }
    return false;
  };
  const card = blocks[0];
  const left = card.x - CORNER;
  const right = card.x + card.w + CORNER;
  const top = Math.min(...blocks.map((box) => box.y)) - CORNER;
  const bottom = card.y + card.h + CORNER;
  const corners = [{ x: left, y: top }, { x: right, y: top }, { x: right, y: bottom }, { x: left, y: bottom }]
    .filter((p) => p.x > SIDE && p.x < w - SIDE && p.y > BELOW && p.y < h - PASS_Y - 6);
  const ways = [
    [to],
    ...corners.map((a) => [a, to]),
    ...corners.flatMap((a) => corners.filter((b) => b !== a).map((b) => [a, b, to])),
  ];
  let best = [to];
  let least = Infinity;
  for (const way of ways) {
    let length = 0;
    let last = from;
    for (const point of way) {
      length += blocked(last, point) ? Infinity : distance(last, point);
      last = point;
    }
    if (length < least) {
      best = way;
      least = length;
    }
  }
  return best;
}

export class LensRobot {
  /** Its shoulder; null until the first frame. */
  at: Point | null = null;
  /** The middle of the glass. */
  lens: Point = { x: 0, y: 0 };
  mode: "look" | "walk" | "drag" = "look";
  /** Which way the glass is held this frame, in radians. */
  angle = AIMS_LEFT[0];
  /** How fast it is walking, 0 to about 1, and how far through its stride it is. */
  moving = 0;
  stride = 0;
  bob = 0;
  /** How far its legs trail behind while it is carried. */
  swing = 0;
  /** Someone has picked it up at least once. */
  met = false;

  private aim = AIMS_LEFT[0];
  private goal: Goal | null = null;
  private way: Point[] = [];
  private lookUntil: number | null = null;
  private quietUntil = 0;
  private found: Mood | null = null;
  private passing: Mood = "calm";
  private passingUntil = 0;
  private shake = 0;
  private hold: Point = { x: 0, y: 0 };
  private heldAt = 0;
  private size = { w: 0, h: 0 };

  constructor(private random: () => number = Math.random) {}

  /** Stands still until then, as while someone types. */
  hush(until: number) {
    this.quietUntil = until;
  }

  show(mood: Mood, until: number) {
    this.passing = mood;
    this.passingUntil = until;
  }

  grab(pointer: Point, now: number) {
    if (!this.at) return;
    this.hold = { x: this.at.x - pointer.x, y: this.at.y - pointer.y };
    this.mode = "drag";
    this.heldAt = now;
    this.shake = 0;
    this.met = true;
  }

  pull(pointer: Point, world: Pick<LensWorld, "w" | "h">) {
    if (this.mode !== "drag" || !this.at) return;
    const next = {
      x: clamp(pointer.x + this.hold.x, -40, world.w + 40),
      y: clamp(pointer.y + this.hold.y, -20, world.h + 60),
    };
    this.swing += (next.x - this.at.x) * 0.9;
    this.shake += distance(next, this.at);
    this.at = next;
  }

  drop(now: number) {
    if (this.mode !== "drag") return;
    const dizzy = this.moodAt(now) === "dizzy";
    this.mode = "look";
    this.lookUntil = now + 1800;
    this.goal = null;
    if (!dizzy) this.show("wink", now + 1400);
  }

  moodAt(now: number): Mood {
    if (this.mode === "drag") {
      if (this.shake > 900) return "dizzy";
      return now - this.heldAt < 900 ? "wow" : "calm";
    }
    if (now < this.passingUntil) return this.passing;
    if (now < this.quietUntil) return "happy";
    return this.mode === "look" && this.found ? this.found : "calm";
  }

  /** Moves everything on by `dt` seconds. `still` keeps it where it is, without any sway. */
  advance(now: number, dt: number, world: LensWorld, still = false) {
    if (!this.at) this.place(world);
    else if (world.w !== this.size.w || world.h !== this.size.h) {
      this.at = { x: clamp(this.at.x, SIDE, world.w - SIDE), y: clamp(this.at.y, ABOVE, world.h - BELOW) };
      if (this.mode === "walk") this.rest(now, 0);
    }
    this.size = { w: world.w, h: world.h };
    this.lookUntil ??= now + 2600;

    this.moving = 0;
    if (!still && now >= this.quietUntil) {
      if (this.mode === "look" && now > this.lookUntil) this.setOff(now, world);
      if (this.mode === "walk") this.walk(now, dt);
    }

    const held = this.mode === "drag";
    const aim = this.goal && !held ? this.goal.aim : this.aim;
    this.aim += (aim - this.aim) * (1 - Math.exp(-dt * 3.2));
    this.stride += dt * 10.5 * this.moving;
    this.swing *= Math.exp(-dt * 5);
    this.shake *= Math.exp(-dt * 2.2);
    this.bob = this.moving ? -Math.abs(Math.sin(this.stride)) * 3.2 : 0;
    const sway = still || held ? 0 : Math.sin((now / 1000) * 1.5) * 0.045 + Math.sin(this.stride) * 0.02 * Math.min(1, this.moving);
    this.angle = this.aim + sway;
    this.lens = this.lensFrom(this.at!, this.angle, this.bob);
  }

  private lensFrom(at: Point, angle: number, bob = 0): Point {
    return { x: at.x + REACH * Math.cos(angle), y: at.y + bob + 6 + REACH * Math.sin(angle) };
  }

  private place(world: LensWorld) {
    const { x, y } = world.start();
    this.at = {
      x: clamp(x - REACH * Math.cos(this.aim), SIDE, world.w - SIDE),
      y: clamp(y - REACH * Math.sin(this.aim), ABOVE, world.h - BELOW),
    };
    this.lens = this.lensFrom(this.at, this.aim);
    if (!world.blocks().some((box) => near(box, this.at!.x, this.at!.y, SIDE, STOP_Y))) return;
    const free = this.choose(world);
    if (free) {
      this.at = { x: free.x, y: free.y };
      this.aim = free.aim;
    }
  }

  private setOff(now: number, world: LensWorld) {
    this.goal = this.choose(world);
    if (!this.goal) {
      this.lookUntil = now + 800;
      return;
    }
    this.mode = "walk";
    this.found = null;
    this.way = route(this.at!, this.goal, world.blocks(), world.w, world.h);
  }

  private walk(now: number, dt: number) {
    const next = this.way[0];
    const last = this.way.length === 1;
    const at = this.at!;
    const left = distance(next, at);
    if (!last && left < 8) {
      this.way.shift();
    } else if (left < 2) {
      const luck = this.random();
      this.found = this.goal?.onText ? (luck < 0.2 ? "love" : "happy") : luck < 0.3 ? "sleepy" : "sad";
      this.rest(now, 1700 + this.random() * 1700);
    } else {
      const speed = SPEED * (last ? Math.min(1, 0.25 + left / 60) : 1);
      const step = Math.min(left, speed * dt);
      this.at = { x: at.x + ((next.x - at.x) / left) * step, y: at.y + ((next.y - at.y) / left) * step };
      this.moving = speed / SPEED;
    }
  }

  private rest(now: number, ms: number) {
    this.mode = "look";
    this.lookUntil = now + ms;
  }

  /** Something to look at, usually words, and a place to stand while looking. */
  private choose(world: LensWorld): Goal | null {
    const { w, h } = world;
    const blocks = world.blocks();
    const text = world.text();
    const taken = (x: number, y: number, mx: number, my: number) => blocks.some((box) => near(box, x, y, mx, my));
    const clear = LENS_RADIUS * 0.7;
    const edge = LENS_RADIUS * 0.6;
    for (let i = 0; i < 60; i++) {
      const onText = text.length > 0 && this.random() < 0.85;
      let look = { x: edge + this.random() * (w - edge * 2), y: edge + this.random() * (h - edge * 2) };
      if (onText) {
        const box = text[Math.floor(this.random() * text.length)];
        look = { x: box.x + box.w * (0.15 + this.random() * 0.7), y: box.y + box.h * (0.2 + this.random() * 0.6) };
      }
      if (taken(look.x, look.y, clear, clear) || distance(look, this.lens) < Math.min(170, w * 0.25)) continue;
      for (const aim of look.x > this.at!.x ? AIMS_RIGHT : AIMS_LEFT) {
        const x = look.x - REACH * Math.cos(aim);
        const y = look.y - 6 - REACH * Math.sin(aim);
        const onPage = x >= SIDE && x <= w - SIDE && y >= ABOVE && y <= h - BELOW;
        if (onPage && !taken(x, y, SIDE, STOP_Y)) return { x, y, aim, onText };
      }
    }
    return null;
  }
}
