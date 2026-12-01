import { describe, expect, it } from "vitest";
import { shouldTriggerRevertShortcut } from "./revertShortcut";
import type { CardData } from "./ThreadNodeCard";

type Status = NonNullable<CardData["revert"]>["status"];

function card(status: Status | null): CardData {
  return { revert: status ? { status, onRevert: () => {} } : undefined } as unknown as CardData;
}

function key(k: string, opts: Partial<KeyboardEvent> = {}, typing = false): KeyboardEvent {
  return {
    key: k,
    ctrlKey: false,
    metaKey: false,
    altKey: false,
    target: { closest: () => (typing ? {} : null) },
    ...opts,
  } as unknown as KeyboardEvent;
}

describe("shouldTriggerRevertShortcut", () => {
  it("fires for r and R when the selected card can be reverted", () => {
    expect(shouldTriggerRevertShortcut(key("r"), card("available"))).toBe(true);
    expect(shouldTriggerRevertShortcut(key("R"), card("available"))).toBe(true);
  });

  it("ignores auto-repeat from a held key", () => {
    expect(shouldTriggerRevertShortcut(key("r", { repeat: true }), card("available"))).toBe(false);
  });

  it("does not fire for other keys", () => {
    expect(shouldTriggerRevertShortcut(key("f"), card("available"))).toBe(false);
  });

  it("does not fire while typing in a field", () => {
    expect(shouldTriggerRevertShortcut(key("r", {}, true), card("available"))).toBe(false);
  });

  it("does not fire with ctrl, meta or alt held", () => {
    for (const mod of ["ctrlKey", "metaKey", "altKey"] as const) {
      expect(shouldTriggerRevertShortcut(key("r", { [mod]: true }), card("available"))).toBe(false);
    }
  });

  it("does not fire unless the status is available", () => {
    for (const s of ["none", "reverted", "waiting"] as const) {
      expect(shouldTriggerRevertShortcut(key("r"), card(s))).toBe(false);
    }
  });

  it("does not fire without a selected card or revert data", () => {
    expect(shouldTriggerRevertShortcut(key("r"), undefined)).toBe(false);
    expect(shouldTriggerRevertShortcut(key("r"), card(null))).toBe(false);
  });
});
