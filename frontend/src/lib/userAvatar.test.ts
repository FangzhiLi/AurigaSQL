import { describe, expect, it } from "vitest";
import { greetingName, userInitials } from "./userAvatar";

describe("userInitials", () => {
  it.each([
    ["Alex Chen", "AC"], ["alex", "A"], ["Ana María de la Cruz", "AC"], ["  Priya   Nair ", "PN"],
    ["王小明", "王"], ["林 书豪", "林"], ["Zoë Öz", "ZÖ"], ["élan", "É"], ["👩‍🔬 Lab", "👩‍🔬L"],
  ])("%s → %s", (name, initials) => expect(userInitials(name)).toBe(initials));
});

describe("greetingName", () => {
  it("uses the first word, or nothing when that is too long", () => {
    expect(greetingName("Alex Chen")).toBe("Alex");
    expect(greetingName("王小明")).toBe("王小明");
    expect(greetingName("a-very-long-single-name")).toBeNull();
  });
});
