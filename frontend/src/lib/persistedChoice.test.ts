import { describe, expect, it } from "vitest";
import { createPersistedChoice } from "./persistedChoice";

describe("createPersistedChoice", () => {
  it("keeps the value in memory without storage, and clears back to the fallback", () => {
    const choice = createPersistedChoice("aurigasql-test-choice", ["a", "b"] as const, "a");
    expect(choice.get()).toBe("a");
    choice.set("b");
    expect(choice.get()).toBe("b");
    choice.clear();
    expect(choice.get()).toBe("a");
  });
});
