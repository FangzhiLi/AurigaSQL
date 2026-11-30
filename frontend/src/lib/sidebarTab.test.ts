import { afterEach, describe, expect, it } from "vitest";
import { createPersistedChoice } from "./persistedChoice";
import {
  getSidebarRevealCount,
  getSidebarTab,
  resetSidebarTabForTests,
  revealSidebarTab,
  setSidebarTab,
} from "./sidebarTab";

afterEach(resetSidebarTabForTests);

describe("sidebar tab", () => {
  it("defaults to chats", () => {
    expect(getSidebarTab()).toBe("chats");
  });

  it("remembers the last tab", () => {
    setSidebarTab("data");
    expect(getSidebarTab()).toBe("data");
  });

  it("reveal sets the tab and bumps the request count", () => {
    const before = getSidebarRevealCount();
    revealSidebarTab("data");
    expect(getSidebarTab()).toBe("data");
    expect(getSidebarRevealCount()).toBe(before + 1);
  });
});

describe("createPersistedChoice", () => {
  it("keeps the value in memory without storage", () => {
    const choice = createPersistedChoice("aurigasql-test-choice", ["a", "b"] as const, "a");
    expect(choice.get()).toBe("a");
    choice.set("b");
    expect(choice.get()).toBe("b");
  });
});
