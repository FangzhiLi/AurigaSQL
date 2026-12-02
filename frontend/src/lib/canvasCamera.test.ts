import { describe, expect, it } from "vitest";
import { panToReveal, visibleCanvasRect } from "./canvasCamera";

const visible = { x: 60, y: 60, width: 1000, height: 600 };

describe("visibleCanvasRect", () => {
  it("removes chrome and padding from the host", () => {
    // Clear of the tool rail on the left.
    expect(visibleCanvasRect({ width: 1600, height: 1000 }, { left: 0, right: 0 }, false)).toEqual({
      x: 96,
      y: 60,
      width: 1444,
      height: 880,
    });
    expect(visibleCanvasRect({ width: 1600, height: 1000 }, { left: 560, right: 600 }, false)).toEqual({
      x: 620,
      y: 60,
      width: 360,
      height: 880,
    });
  });

  it("uses tighter padding when embedded", () => {
    expect(visibleCanvasRect({ width: 800, height: 600 }, { left: 0, right: 0 }, true)).toEqual({
      x: 64,
      y: 44,
      width: 692,
      height: 512,
    });
  });
});

describe("panToReveal", () => {
  it("leaves the viewport alone when the bounds are already visible", () => {
    expect(panToReveal({ x: 0, y: 0, zoom: 1 }, { x: 100, y: 100, width: 300, height: 100 }, visible)).toBeNull();
  });

  it("pans up just enough to show bounds below the visible area", () => {
    // Bottom edge at 900 must move to 660.
    expect(panToReveal({ x: 0, y: 0, zoom: 1 }, { x: 100, y: 800, width: 300, height: 100 }, visible)).toEqual({
      x: 0,
      y: -240,
      zoom: 1,
    });
  });

  it("pans right to show bounds left of the visible area, keeping zoom", () => {
    expect(panToReveal({ x: 0, y: 0, zoom: 0.5 }, { x: -400, y: 200, width: 200, height: 100 }, visible)).toEqual({
      x: 260,
      y: 0,
      zoom: 0.5,
    });
  });

  it("shows the top-left of bounds larger than the visible area", () => {
    expect(panToReveal({ x: 0, y: 0, zoom: 1 }, { x: 0, y: 1000, width: 1200, height: 900 }, visible)).toEqual({
      x: 60,
      y: -940,
      zoom: 1,
    });
  });

  it("ignores non-finite input", () => {
    expect(panToReveal({ x: 0, y: 0, zoom: 1 }, { x: Number.NaN, y: 0, width: 10, height: 10 }, visible)).toBeNull();
    expect(panToReveal({ x: 0, y: 0, zoom: 0 }, { x: 0, y: 0, width: 10, height: 10 }, visible)).toBeNull();
  });
});
