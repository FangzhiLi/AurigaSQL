import { describe, expect, it } from "vitest";
import {
  REENTER_KEY_MESSAGE,
  SAVED_KEY_NOT_SENT_NOTE,
  apiKeyPlaceholder,
  keyNeededBeforeConnect,
  savedKeyApplies,
  withSavedKeyNote,
} from "./savedKey";

describe("savedKeyApplies", () => {
  it("matches the backend: whitespace, trailing slashes and case don't count", () => {
    expect(savedKeyApplies("https://relay.example/v1", " https://RELAY.example/v1/ ")).toBe(true);
    expect(savedKeyApplies("", "")).toBe(true);
    expect(savedKeyApplies("", "  ")).toBe(true);
  });

  it("treats any other host, path or scheme as a new address", () => {
    expect(savedKeyApplies("https://relay.example/v1", "https://evil.example/v1")).toBe(false);
    expect(savedKeyApplies("https://relay.example/v1", "https://relay.example/v2")).toBe(false);
    expect(savedKeyApplies("https://relay.example/v1", "http://relay.example/v1")).toBe(false);
    expect(savedKeyApplies("", "https://api.openai.com/v1")).toBe(false);
  });
});

describe("apiKeyPlaceholder", () => {
  it("asks for a key when nothing is saved", () => {
    expect(apiKeyPlaceholder({ hasSavedKey: false, savedApiBase: "https://a.example", apiBase: "https://b.example" })).toBe(
      "Paste API key",
    );
  });

  it("keeps the saved key for the same endpoint", () => {
    expect(apiKeyPlaceholder({ hasSavedKey: true, savedApiBase: "https://a.example/v1", apiBase: "https://a.example/v1/" })).toBe(
      "Saved — leave blank to keep it",
    );
  });

  it("asks for the key again once the endpoint changes", () => {
    expect(apiKeyPlaceholder({ hasSavedKey: true, savedApiBase: "https://a.example/v1", apiBase: "https://b.example/v1" })).toBe(
      "Enter the key again for this address",
    );
  });
});

describe("keyNeededBeforeConnect", () => {
  const changed = { hasSavedKey: true, savedApiBase: "https://a.example/v1", apiBase: "https://b.example/v1" };

  it("stops Connect when a required key was saved for another endpoint", () => {
    expect(keyNeededBeforeConnect({ ...changed, typedKey: "", keyOptional: false })).toBe(REENTER_KEY_MESSAGE);
    expect(keyNeededBeforeConnect({ ...changed, typedKey: "   ", keyOptional: false })).toBe(REENTER_KEY_MESSAGE);
  });

  it("lets Connect go ahead once a key is typed", () => {
    expect(keyNeededBeforeConnect({ ...changed, typedKey: "sk-new", keyOptional: false })).toBeNull();
  });

  it("lets Connect go ahead for the same endpoint, a new profile, or an optional key", () => {
    expect(keyNeededBeforeConnect({ ...changed, apiBase: "https://a.example/v1/", typedKey: "", keyOptional: false })).toBeNull();
    expect(keyNeededBeforeConnect({ ...changed, hasSavedKey: false, typedKey: "", keyOptional: false })).toBeNull();
    expect(keyNeededBeforeConnect({ ...changed, typedKey: "", keyOptional: true })).toBeNull();
  });
});

describe("withSavedKeyNote", () => {
  const changed = { hasSavedKey: true, savedApiBase: "https://a.example/v1", apiBase: "https://b.example/v1", typedKey: "" };
  const failure = "b.example rejected the API key. Check that it is copied in full and still active.";

  it("explains a failed test at a new endpoint that went out without the saved key", () => {
    expect(withSavedKeyNote(failure, changed)).toBe(`${failure} ${SAVED_KEY_NOT_SENT_NOTE}`);
  });

  it("leaves the error alone when a key was typed, the endpoint is the same, or nothing was saved", () => {
    expect(withSavedKeyNote(failure, { ...changed, typedKey: "sk-new" })).toBe(failure);
    expect(withSavedKeyNote(failure, { ...changed, apiBase: "https://a.example/v1/" })).toBe(failure);
    expect(withSavedKeyNote(failure, { ...changed, hasSavedKey: false })).toBe(failure);
  });
});
