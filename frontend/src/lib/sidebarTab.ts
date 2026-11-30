import { useSyncExternalStore } from "react";
import { createPersistedChoice } from "./persistedChoice";

/** Which list the sidebar shows. Remembered per browser, shared by the home and chat pages. */
export type SidebarTab = "chats" | "data";

const tab = createPersistedChoice<SidebarTab>("aurigasql-sidebar-tab", ["chats", "data"], "chats");

export const getSidebarTab = tab.get;
export const setSidebarTab = tab.set;
export const useSidebarTab = tab.use;

/* Requests to open the sidebar on a tab (e.g. from the composer's source pill while the
   sidebar is collapsed). Kept in memory only: a counter the sidebar watches. */
let revealCount = 0;
const revealListeners = new Set<() => void>();

export function revealSidebarTab(next: SidebarTab) {
  setSidebarTab(next);
  revealCount += 1;
  revealListeners.forEach((listener) => listener());
}

export function getSidebarRevealCount(): number {
  return revealCount;
}

function subscribeReveal(listener: () => void) {
  revealListeners.add(listener);
  return () => {
    revealListeners.delete(listener);
  };
}

export function useSidebarRevealCount(): number {
  return useSyncExternalStore(subscribeReveal, getSidebarRevealCount, getSidebarRevealCount);
}

export function resetSidebarTabForTests() {
  tab.clear();
  revealCount = 0;
}
