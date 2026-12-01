import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ActionPillRow, RevertPill, pillRowStyle } from "./RevertPill";

describe("action pills", () => {
  it("never wrap and keep one fixed size, disabled or not", () => {
    for (const status of ["available", "none"] as const) {
      const html = renderToStaticMarkup(<RevertPill status={status} onRevert={() => {}} />);
      expect(html).toContain("whitespace-nowrap");
      expect(html).toContain("shrink-0");
      expect(html).toContain("text-[12px]");
    }
  });

  it("centres the pill row in half the supplied gap", () => {
    expect(pillRowStyle(36)).toEqual({ top: "calc(100% + 18px)", transform: "translateY(-50%)" });
    expect(pillRowStyle(50).top).toBe("calc(100% + 25px)");
  });

  it("puts the connector line between the pills when both show", () => {
    const html = renderToStaticMarkup(
      <ActionPillRow gap={36} primary={<button>Follow Up</button>} secondary={<RevertPill status="available" onRevert={() => {}} />} />,
    );
    expect(html).toContain("left-1/2");
    expect(html).toContain("whitespace-nowrap");
    expect(html).toContain("w-max");
    expect(html).toContain("top:calc(100% + 18px)");
    expect(html).toContain("translateY(-50%)");
    expect(html).toContain("translateX(calc(-100% - 4px))"); // Follow Up ends 4px left of the line
    expect(html).toContain("translateX(4px)"); // Revert starts 4px right of it
  });

  it("centres a lone Follow Up on the line", () => {
    const html = renderToStaticMarkup(<ActionPillRow gap={50} compact primary={<button>Follow Up</button>} />);
    expect(html).toContain("top:calc(100% + 25px)");
    expect(html).toContain("translateX(-50%)");
    expect(html).not.toContain("translateX(3px)");
  });
});
