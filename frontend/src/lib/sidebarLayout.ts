import { useSyncExternalStore } from "react";
import { createPersistedChoice } from "./persistedChoice";

/** Whether the sidebar's Data source section is collapsed to its header. Remembered per browser. */
export const dataSectionCollapsed = createPersistedChoice("aurigasql-data-section", ["open", "collapsed"], "open");

/* How much of the sidebar the Data source section may take (its max height), set by the divider. */
export const DEFAULT_DATA_SPLIT = 0.45;
const MIN_DATA_SPLIT = 0.15;
const MAX_DATA_SPLIT = 0.85;
const SPLIT_KEY = "aurigasql-data-split";

export function clampDataSplit(value: unknown): number {
  if (typeof value !== "number" || !Number.isFinite(value)) return DEFAULT_DATA_SPLIT;
  return Math.min(MAX_DATA_SPLIT, Math.max(MIN_DATA_SPLIT, value));
}

/** The largest split that keeps the divider's line in the lower half of the window, given the split
 *  area's bottom edge and height (px), the window height, and how far above the section's top
 *  edge the line is drawn (px). */
export function halfViewportSplit(areaBottom: number, areaHeight: number, viewportHeight: number, lineAbove = 0): number {
  if (!(areaHeight > 0)) return MAX_DATA_SPLIT;
  return clampDataSplit((areaBottom - viewportHeight / 2 - lineAbove) / areaHeight);
}

const splitListeners = new Set<() => void>();
let splitMemory: number | null = null; // used when storage is unavailable

export function getDataSplit(): number {
  if (splitMemory !== null) return splitMemory;
  try {
    const raw = window.localStorage.getItem(SPLIT_KEY);
    return raw === null ? DEFAULT_DATA_SPLIT : clampDataSplit(Number(raw));
  } catch {
    return DEFAULT_DATA_SPLIT;
  }
}

export function setDataSplit(value: number) {
  const next = clampDataSplit(value);
  try {
    window.localStorage.setItem(SPLIT_KEY, String(next));
    splitMemory = null;
  } catch {
    splitMemory = next;
  }
  splitListeners.forEach((listener) => listener());
}

function subscribeSplit(listener: () => void) {
  splitListeners.add(listener);
  return () => {
    splitListeners.delete(listener);
  };
}

export function useDataSplit(): number {
  return useSyncExternalStore(subscribeSplit, getDataSplit, getDataSplit);
}

/* Drag the divider below the header plus this many px of rows and the section collapses on release. */
const COLLAPSE_SLACK_PX = 16;

/** Where a divider drag leaves the open section, from the height it would have, its header's
 *  height and the split area's height (px): the split to draw (never under the header nor over
 *  maxSplit), and whether releasing there collapses the section to its header. */
export function dragDataSection(
  sectionPx: number,
  headerPx: number,
  areaPx: number,
  maxSplit: number,
): { split: number; collapse: boolean } {
  if (!(areaPx > 0)) return { split: maxSplit, collapse: false };
  const collapse = sectionPx < headerPx + COLLAPSE_SLACK_PX;
  const shownPx = collapse ? headerPx : sectionPx;
  return { split: Math.min(shownPx / areaPx, maxSplit), collapse };
}

/* The height the divider was last dragged to, held for this page load only (in memory, shared by
   every page's sidebar). A reload starts from fitting the rows again, under the saved split. */
let heldSplit: number | null = null;
const heldListeners = new Set<() => void>();

export function getHeldDataSplit(): number | null {
  return heldSplit;
}

export function setHeldDataSplit(value: number | null) {
  // No saved minimum here: a dragged height may go down to the section's header.
  heldSplit = value === null || !Number.isFinite(value) ? null : Math.min(MAX_DATA_SPLIT, Math.max(0, value));
  heldListeners.forEach((listener) => listener());
}

function subscribeHeld(listener: () => void) {
  heldListeners.add(listener);
  return () => {
    heldListeners.delete(listener);
  };
}

export function useHeldDataSplit(): number | null {
  return useSyncExternalStore(subscribeHeld, getHeldDataSplit, getHeldDataSplit);
}

/* Requests to show the data sources (e.g. from the composer's source pill): open the section
   and let the sidebar expand and scroll to the pick. In memory only. */
let revealCount = 0;
const revealListeners = new Set<() => void>();

export function revealDataSources() {
  dataSectionCollapsed.set("open");
  revealCount += 1;
  revealListeners.forEach((listener) => listener());
}

export function getDataRevealCount(): number {
  return revealCount;
}

function subscribeReveal(listener: () => void) {
  revealListeners.add(listener);
  return () => {
    revealListeners.delete(listener);
  };
}

export function useDataRevealCount(): number {
  return useSyncExternalStore(subscribeReveal, getDataRevealCount, getDataRevealCount);
}

export function resetSidebarLayoutForTests() {
  dataSectionCollapsed.clear();
  splitMemory = null;
  try {
    window.localStorage.removeItem(SPLIT_KEY);
  } catch {
    // No storage in tests.
  }
  revealCount = 0;
  heldSplit = null;
}

/** The Data source section is open when saved open, or while a suggestion is shown, unless the
 *  user closed it during that same suggestion. */
export function isDataSectionOpen(
  stored: "open" | "collapsed",
  suggestedId: string | null | undefined,
  dismissedSuggestionId: string | null,
): boolean {
  if (stored === "open") return true;
  return Boolean(suggestedId) && suggestedId !== dismissedSuggestionId;
}
