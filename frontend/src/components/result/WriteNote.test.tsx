import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { WriteNote } from "./WriteNote";

describe("WriteNote", () => {
  it("renders the text as muted plain text", () => {
    const html = renderToStaticMarkup(<WriteNote text="No change made: <b>x</b>" />);
    expect(html).toContain("No change made: &lt;b&gt;x&lt;/b&gt;");
    expect(html).toContain("text-faint");
  });
  it("carries its own bottom margin so no wrapper is needed", () => {
    expect(renderToStaticMarkup(<WriteNote text="x" />)).toContain("mb-1");
  });
  it("renders nothing without text", () => {
    expect(renderToStaticMarkup(<WriteNote text={null} />)).toBe("");
  });
});
