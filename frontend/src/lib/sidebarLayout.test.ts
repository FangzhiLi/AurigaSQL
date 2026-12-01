import { afterEach, describe, expect, it } from "vitest";
import {
  clampDataSplit,
  DEFAULT_DATA_SPLIT,
  dataSectionCollapsed,
  getDataRevealCount,
  getDataSplit,
  isDataSectionOpen,
  resetSidebarLayoutForTests,
  revealDataSources,
  setDataSplit,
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
