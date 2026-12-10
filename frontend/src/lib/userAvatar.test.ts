import { describe, expect, it } from "vitest";
import { USER_AVATAR_TONES, greetingName, userInitials, userTone } from "./userAvatar";

describe("userInitials", () => {
  it.each([
    ["Alex Chen", "AC"], ["alex", "A"], ["Ana María de la Cruz", "AC"], ["  Priya   Nair ", "PN"],
    ["王小明", "王"], ["林 书豪", "林"], ["Zoë Öz", "ZÖ"], ["élan", "É"], ["👩‍🔬 Lab", "👩‍🔬L"],
  ])("%s → %s", (name, initials) => expect(userInitials(name)).toBe(initials));
});

describe("userTone", () => {
  it("is always one of the colors, the same for the same id, and spread over different ids", () => {
    const tones = Array.from({ length: 100 }, (_, i) => userTone(`user-${i}`));
    for (const tone of tones) expect(tone).toBeLessThan(USER_AVATAR_TONES);
    expect(new Set(tones).size).toBe(USER_AVATAR_TONES);
    expect(userTone("user-7")).toBe(tones[7]);
  });
});

describe("greetingName", () => {
  it("uses the first word, or nothing when that is too long", () => {
    expect(greetingName("Alex Chen")).toBe("Alex");
    expect(greetingName("王小明")).toBe("王小明");
    expect(greetingName("a-very-long-single-name")).toBeNull();
  });
});
