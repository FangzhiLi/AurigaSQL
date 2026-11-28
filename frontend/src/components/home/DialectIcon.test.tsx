import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DialectIcon } from "./DialectIcon";

describe("DialectIcon", () => {
  it("is announced as the engine name by default", () => {
    const html = renderToStaticMarkup(<DialectIcon dialect="sqlite" />);

    expect(html).toContain('role="img"');
    expect(html).toContain('aria-label="SQLite"');
  });

  it("is hidden from screen readers when the engine name is already written next to it", () => {
    // Engine buttons read "SQLite SQLite" when both the icon and the label are announced.
    const html = renderToStaticMarkup(<DialectIcon dialect="sqlite" decorative />);

    expect(html).toContain('aria-hidden="true"');
    expect(html).not.toContain("aria-label");
    expect(html).not.toContain("<title>");
  });
});
