import { describe, expect, it } from "vitest";
import { LENS_RADIUS, LensRobot, type Box, type LensWorld, type Point } from "./lensRobot";

const CARD: Box = { x: 440, y: 265, w: 400, h: 290 };
const PEEK: Box = { x: 562, y: 187, w: 156, h: 91 };
const TEXT: Box[] = [
  { x: 20, y: 20, w: 120, h: 30 }, { x: 40, y: 85, w: 70, h: 20 }, { x: 560, y: 175, w: 480, h: 50 },
  { x: 420, y: 580, w: 200, h: 60 }, { x: 900, y: 590, w: 200, h: 40 }, { x: 40, y: 690, w: 60, h: 20 },
];
const world = (over: Partial<LensWorld> = {}): LensWorld =>
  ({ w: 1280, h: 800, start: () => ({ x: 940, y: 200 }), blocks: () => [CARD, PEEK], text: () => TEXT, ...over });
const inside = (p: Point, b: Box) => p.x > b.x && p.x < b.x + b.w && p.y > b.y && p.y < b.y + b.h;

/** The same numbers every run. */
function seeded(seed: number) {
  return () => {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  };
}

/** Runs the robot for this many seconds, at 30 frames a second. */
function run(robot: LensRobot, at: LensWorld, from: number, seconds: number, each: () => void = () => {}) {
  for (let i = 0; i < seconds * 30; i++) {
    robot.advance(from + i * 33, 0.033, at);
    each();
  }
  return from + seconds * 30 * 33;
}

describe("LensRobot", () => {
  it("wanders the page without ever going behind the card", () => {
    for (const seed of [1, 2, 3]) {
      const robot = new LensRobot(seeded(seed));
      const places = new Set<string>();
      let behind = 0;
      run(robot, world(), 0, 600, () => {
        if (inside(robot.at!, CARD) || inside(robot.at!, PEEK)) behind++;
        places.add(`${Math.round(robot.at!.x / 200)},${Math.round(robot.at!.y / 200)}`);
      });
      expect(behind).toBe(0);
      expect(places.size).toBeGreaterThan(6);
    }
  });

  it("stops with the lens on the page, clear of the card", () => {
    const robot = new LensRobot(seeded(7));
    let stops = 0;
    let was = robot.mode;
    run(robot, world(), 0, 600, () => {
      if (was === "walk" && robot.mode === "look") {
        stops++;
        expect(inside(robot.lens, CARD)).toBe(false);
        expect(robot.lens.x).toBeGreaterThan(0);
        expect(robot.lens.x).toBeLessThan(1280);
      }
      was = robot.mode;
    });
    expect(stops).toBeGreaterThan(30);
  });

  it("stands still while told to, and goes on afterwards", () => {
    const robot = new LensRobot(seeded(1));
    let now = run(robot, world(), 0, 1);
    robot.hush(now + 10_000);
    now = run(robot, world(), now, 0.1);
    const before = { ...robot.at! };
    now = run(robot, world(), now, 9);
    expect(robot.at).toEqual(before);
    expect(robot.moodAt(now)).toBe("happy");
    run(robot, world(), now, 12);
    expect(robot.at).not.toEqual(before);
  });

  it("follows the pointer when dragged, and stays put while held", () => {
    const robot = new LensRobot(seeded(1));
    const now = run(robot, world(), 0, 1);
    const start = { ...robot.at! };
    robot.grab(start, now);
    robot.pull({ x: start.x - 100, y: start.y + 40 }, world());
    expect(robot.at).toEqual({ x: start.x - 100, y: start.y + 40 });
    expect(robot.moodAt(now + 50)).toBe("wow");
    const later = run(robot, world(), now, 10);
    expect(robot.at).toEqual({ x: start.x - 100, y: start.y + 40 });
    robot.drop(later);
    expect(robot.mode).toBe("look");
    expect(robot.moodAt(later + 50)).toBe("wink");
  });

  it("gets dizzy when shaken", () => {
    const robot = new LensRobot(seeded(1));
    const now = run(robot, world(), 0, 1);
    const start = { ...robot.at! };
    robot.grab(start, now);
    for (let i = 0; i < 20; i++) robot.pull({ x: start.x + (i % 2 ? 120 : -120), y: start.y }, world());
    expect(robot.moodAt(now + 100)).toBe("dizzy");
  });

  it("comes back into view when the window gets smaller", () => {
    const robot = new LensRobot(seeded(1));
    const now = run(robot, world(), 0, 1);
    const small = world({ w: 700, h: 500 });
    robot.advance(now, 0.033, small);
    expect(robot.at!.x).toBeLessThan(700);
    expect(robot.at!.y).toBeLessThan(500);
  });

  it("waits where it is when there is nowhere to go", () => {
    const robot = new LensRobot(seeded(1));
    const full = world({ blocks: () => [{ x: 0, y: 0, w: 1280, h: 800 }] });
    run(robot, full, 0, 10);
    expect(robot.mode).toBe("look");
    expect(Number.isFinite(robot.lens.x + robot.lens.y)).toBe(true);
    expect(LENS_RADIUS).toBeGreaterThan(0);
  });
});
