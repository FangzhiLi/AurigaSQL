import { afterEach, describe, expect, it } from "vitest";
import {
  clampDataSplit,
  DEFAULT_DATA_SPLIT,
  dataSectionCollapsed,
  dragDataSection,
  getDataRevealCount,
  getDataSplit,
  getHeldDataSplit,
  halfViewportSplit,
  isDataSectionOpen,
  resetSidebarLayoutForTests,
  revealDataSources,
  setDataSplit,
  setHeldDataSplit,
} from "./sidebarLayout";

afterEach(resetSidebarLayoutForTests);

describe("data split", () => {
  it("clamps the split and rejects junk", () => {
    expect(clampDataSplit(0.05)).toBe(0.15);
    expect(clampDataSplit(0.95)).toBe(0.85);
    expect(clampDataSplit(0.5)).toBe(0.5);
    for (const junk of [Number.NaN, "x", undefined, null, Infinity]) expect(clampDataSplit(junk)).toBe(DEFAULT_DATA_SPLIT);
    expect(DEFAULT_DATA_SPLIT).toBe(0.45);
  });

  it("remembers the split", () => {
    expect(getDataSplit()).toBe(0.45);
    setDataSplit(0.6);
    expect(getDataSplit()).toBe(0.6);
    setDataSplit(2);
    expect(getDataSplit()).toBe(0.85);
  });
});

describe("held split", () => {
  it("holds a dragged height for this page load only, clamped", () => {
    expect(getHeldDataSplit()).toBeNull();
    setHeldDataSplit(2);
    expect(getHeldDataSplit()).toBe(0.85);
    // Below the saved minimum: a dragged height may go down to the header.
    setHeldDataSplit(0.05);
    expect(getHeldDataSplit()).toBe(0.05);
    setHeldDataSplit(null);
    expect(getHeldDataSplit()).toBeNull();
    setHeldDataSplit(0.3);
    resetSidebarLayoutForTests();
    expect(getHeldDataSplit()).toBeNull();
  });
});

describe("dragDataSection", () => {
  // A 1000 px split area, a 30 px header, the divider allowed up to half of the area.
  it("follows the pointer all the way down to the header", () => {
    expect(dragDataSection(400, 30, 1000, 0.5)).toEqual({ split: 0.4, collapse: false });
    expect(dragDataSection(60, 30, 1000, 0.5)).toEqual({ split: 0.06, collapse: false });
  });

  it("collapses once less than a sliver of rows would show, drawn as the header alone", () => {
    expect(dragDataSection(40, 30, 1000, 0.5)).toEqual({ split: 0.03, collapse: true });
    expect(dragDataSection(-200, 30, 1000, 0.5)).toEqual({ split: 0.03, collapse: true });
  });

  it("stops at the top limit", () => {
    expect(dragDataSection(900, 30, 1000, 0.5)).toEqual({ split: 0.5, collapse: false });
  });
});

describe("halfViewportSplit", () => {
  it("stops the divider at half the window height", () => {
    // Split area 120..720 px in an 800 px window: the divider may rise to y = 400, i.e. 320/600 of it.
    expect(halfViewportSplit(720, 600, 800)).toBeCloseTo(320 / 600);
    // The line drawn 10 px above the section puts the section's top 10 px lower.
    expect(halfViewportSplit(720, 600, 800, 10)).toBeCloseTo(310 / 600);
    // Never past the usual bounds.
    expect(halfViewportSplit(720, 600, 300)).toBe(0.85);
    expect(halfViewportSplit(420, 300, 820)).toBe(0.15);
    expect(halfViewportSplit(720, 0, 800)).toBe(0.85);
  });
});

describe("revealDataSources", () => {
  it("opens the data section and bumps the count", () => {
    dataSectionCollapsed.set("collapsed");
    const before = getDataRevealCount();
    revealDataSources();
    expect(dataSectionCollapsed.get()).toBe("open");
    expect(getDataRevealCount()).toBe(before + 1);
  });
});

describe("isDataSectionOpen", () => {
  it("follows the saved choice without a suggestion", () => {
    expect(isDataSectionOpen("open", null, null)).toBe(true);
    expect(isDataSectionOpen("collapsed", null, null)).toBe(false);
  });

  it("opens a collapsed section for a suggestion", () => {
    expect(isDataSectionOpen("collapsed", "s1", null)).toBe(true);
  });

  it("lets the user close it again while that suggestion stands", () => {
    expect(isDataSectionOpen("collapsed", "s1", "s1")).toBe(false);
  });

  it("opens again for a different suggestion", () => {
    expect(isDataSectionOpen("collapsed", "s2", "s1")).toBe(true);
  });
});
