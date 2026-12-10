import { afterEach, describe, expect, it, vi } from "vitest";
import { copyText } from "./copyText";
import { newId } from "./newId";

// On plain HTTP, browsers leave out crypto.randomUUID and navigator.clipboard.
afterEach(() => void vi.unstubAllGlobals());

describe("newId", () => {
  it("makes a version 4 UUID without crypto.randomUUID", () => {
    vi.stubGlobal("crypto", { getRandomValues: crypto.getRandomValues.bind(crypto) });
    const ids = Array.from({ length: 50 }, newId);
    for (const id of ids) expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    expect(new Set(ids).size).toBe(50);
  });
});

describe("copyText", () => {
  function stubPage(copied: boolean) {
    const field = { value: "", style: {}, setAttribute: vi.fn(), select: vi.fn(), remove: vi.fn() };
    vi.stubGlobal("navigator", {});
    vi.stubGlobal("HTMLElement", class {});
    vi.stubGlobal("document", {
      activeElement: null, body: { append: vi.fn() }, createElement: () => field, execCommand: () => copied,
    });
    return field;
  }

  it("copies from a hidden field without the Clipboard API", async () => {
    const field = stubPage(true);
    await copyText("SELECT 1");
    expect(field.value).toBe("SELECT 1");
    expect(field.select).toHaveBeenCalled();
    expect(field.remove).toHaveBeenCalled();
  });

  it("rejects when the browser refuses to copy", async () => {
    stubPage(false);
    await expect(copyText("x")).rejects.toThrow();
  });
});
