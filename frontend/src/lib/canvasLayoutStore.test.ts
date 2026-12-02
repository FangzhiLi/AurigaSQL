import { describe, expect, it } from "vitest";
import {
  CANVAS_LAYOUT_STORAGE_KEY,
  clearPendingSpawn,
  followUpSpawnKey,
  loadCanvasLayout,
  pruneCanvasLayouts,
  peekPendingSpawn,
  registerPendingSpawn,
  rootSpawnKey,
  saveCanvasLayout,
  saveCanvasViewport,
} from "./canvasLayoutStore";

function memoryStorage(initial: Record<string, string> = {}) {
  const data = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => void data.set(key, value),
    data,
  };
}

describe("canvas layout store", () => {
  it("round-trips anchors and expanded cards per work", () => {
    const storage = memoryStorage();
    saveCanvasLayout("w1", { anchors: { a: { cx: 200, top: 40 }, b: { dx: 640, dy: 0 } }, expanded: ["a:n2"] }, storage);
    saveCanvasLayout("w2", { anchors: { c: { cx: 0, top: 0 } }, expanded: [] }, storage);
    expect(loadCanvasLayout("w1", storage)).toEqual({ anchors: { a: { cx: 200, top: 40 }, b: { dx: 640, dy: 0 } }, expanded: ["a:n2"] });
    expect(loadCanvasLayout("w2", storage).anchors).toEqual({ c: { cx: 0, top: 0 } });
    expect(loadCanvasLayout("missing", storage)).toEqual({ anchors: {}, expanded: [] });
  });

  it("drops malformed entries instead of failing", () => {
    const storage = memoryStorage({
      [CANVAS_LAYOUT_STORAGE_KEY]: JSON.stringify({
        w: { anchors: { ok: { cx: 1, top: 2 }, bad: { cx: "x" }, nan: { dx: null, dy: 1 } }, expanded: ["a", 3] },
      }),
    });
    expect(loadCanvasLayout("w", storage)).toEqual({ anchors: { ok: { cx: 1, top: 2 } }, expanded: ["a"] });
    expect(loadCanvasLayout("w", memoryStorage({ [CANVAS_LAYOUT_STORAGE_KEY]: "not json" }))).toEqual({ anchors: {}, expanded: [] });
  });

  it("keeps only the most recently used works", () => {
    const storage = memoryStorage();
    for (let i = 0; i < 105; i++) saveCanvasLayout(`w${i}`, { anchors: {}, expanded: [] }, storage, i);
    const stored = JSON.parse(storage.data.get(CANVAS_LAYOUT_STORAGE_KEY)!);
    expect(Object.keys(stored)).toHaveLength(100);
    expect(stored.w0).toBeUndefined();
    expect(stored.w104).toBeDefined();
  });

  it("keeps the viewport separately from anchors and expanded cards", () => {
    const storage = memoryStorage();
    saveCanvasLayout("w", { anchors: { a: { cx: 1, top: 2 } }, expanded: [] }, storage);
    saveCanvasViewport("w", { x: -120, y: 40, zoom: 0.75 }, storage);
    expect(loadCanvasLayout("w", storage).viewport).toEqual({ x: -120, y: 40, zoom: 0.75 });
    // A later layout save does not drop the viewport.
    saveCanvasLayout("w", { anchors: { a: { cx: 5, top: 2 } }, expanded: ["a:n1"] }, storage);
    expect(loadCanvasLayout("w", storage)).toEqual({
      anchors: { a: { cx: 5, top: 2 } },
      expanded: ["a:n1"],
      viewport: { x: -120, y: 40, zoom: 0.75 },
    });
    // A viewport for a canvas with no layout yet creates the entry.
    saveCanvasViewport("fresh", { x: 0, y: 0, zoom: 1 }, storage);
    expect(loadCanvasLayout("fresh", storage)).toEqual({ anchors: {}, expanded: [], viewport: { x: 0, y: 0, zoom: 1 } });
  });

  it("ignores an invalid viewport", () => {
    const storage = memoryStorage();
    saveCanvasViewport("w", { x: Number.NaN, y: 0, zoom: 1 }, storage);
    saveCanvasViewport("w", { x: 0, y: 0, zoom: 0 }, storage);
    expect(loadCanvasLayout("w", storage).viewport).toBeUndefined();
  });

  it("forgets deleted threads on every canvas and drops canvases left empty", () => {
    const storage = memoryStorage();
    saveCanvasLayout("kept", { anchors: { a: { cx: 0, top: 0 }, gone: { dx: 1, dy: 1 } }, expanded: [] }, storage);
    saveCanvasLayout("deleted", { anchors: { x: { cx: 0, top: 0 } }, expanded: [] }, storage);
    saveCanvasViewport("blank", { x: 0, y: 0, zoom: 1 }, storage);
    pruneCanvasLayouts(new Set(["a"]), storage);
    expect(loadCanvasLayout("kept", storage).anchors).toEqual({ a: { cx: 0, top: 0 } });
    expect(JSON.parse(storage.data.get(CANVAS_LAYOUT_STORAGE_KEY)!).deleted).toBeUndefined();
    expect(loadCanvasLayout("blank", storage).viewport).toEqual({ x: 0, y: 0, zoom: 1 });
  });

  it("works without storage", () => {
    expect(loadCanvasLayout("w", null)).toEqual({ anchors: {}, expanded: [] });
    expect(() => saveCanvasLayout("w", { anchors: {}, expanded: [] }, null)).not.toThrow();
  });
});

describe("pending spawns", () => {
  it("is read without being consumed, until cleared", () => {
    const key = rootSpawnKey("  How many heroes?  ");
    expect(key).toBe(rootSpawnKey("How many heroes?"));
    registerPendingSpawn(key, { cx: 10, top: 20 }, 1000);
    expect(peekPendingSpawn(key, 1500)).toEqual({ cx: 10, top: 20 });
    expect(peekPendingSpawn(key, 1600)).toEqual({ cx: 10, top: 20 });
    clearPendingSpawn(key);
    expect(peekPendingSpawn(key, 1700)).toBeNull();
  });

  it("expires", () => {
    const key = followUpSpawnKey("t1", "n5");
    registerPendingSpawn(key, { cx: 1, top: 2 }, 0);
    expect(peekPendingSpawn(key, 3 * 60 * 1000)).toBeNull();
  });
});
