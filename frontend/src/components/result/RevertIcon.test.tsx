import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { RevertIcon } from "./RevertIcon";
import { RevertPill } from "../canvas/RevertPill";

const noop = () => {};

describe("RevertIcon (chat toolbar)", () => {
  it("is disabled with the no-change tooltip for a read-only round", () => {
    const html = renderToStaticMarkup(<RevertIcon status="none" onRevert={noop} />);
    expect(html).toContain('aria-label="Revert this change"');
    expect(html).toContain(' disabled=""');
    expect(html).toContain('aria-disabled="true"');
    expect(html).toContain("No data changed in this round");
  });

  it("is enabled for an applied write", () => {
    const html = renderToStaticMarkup(<RevertIcon status="available" onRevert={noop} />);
    expect(html).toContain('aria-label="Revert this change"');
    expect(html).not.toContain(' disabled=""');
    expect(html).toContain('aria-disabled="false"');
    expect(html).toContain(">Revert this change<");
  });

  it("explains reverted and waiting states", () => {
    expect(renderToStaticMarkup(<RevertIcon status="reverted" onRevert={noop} />)).toContain("Already reverted");
    expect(renderToStaticMarkup(<RevertIcon status="waiting" onRevert={noop} />)).toContain("Waiting for confirmation");
  });

  it("shows an inline error message when given one", () => {
    expect(renderToStaticMarkup(<RevertIcon status="available" onRevert={noop} error="boom" />)).toContain("boom");
  });
});

describe("RevertPill (canvas)", () => {
  it("renders Revert with the R hint, enabled when available", () => {
    const html = renderToStaticMarkup(<RevertPill status="available" onRevert={noop} />);
    expect(html).toContain('aria-label="Revert this change"');
    expect(html).toContain("Revert");
    expect(html).toContain(">R<");
    expect(html).not.toContain(' disabled=""');
  });

  it("is disabled with a state tooltip otherwise", () => {
    const html = renderToStaticMarkup(<RevertPill status="reverted" onRevert={noop} />);
    expect(html).toContain(' disabled=""');
    expect(html).toContain('aria-disabled="true"');
    expect(html).toContain('title="Already reverted"');
  });
});
