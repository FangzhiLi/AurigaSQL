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
