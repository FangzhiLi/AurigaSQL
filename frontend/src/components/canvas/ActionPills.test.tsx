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
    expect(pillRowStyle(36)).toEqual({ top: "calc(100% + 18px)", transform: "translate(-50%, -50%)" });
    expect(pillRowStyle(50).top).toBe("calc(100% + 25px)");
  });

  it("sizes the row to its content and centres it in half the gap, with or without Revert", () => {
    const both = renderToStaticMarkup(
      <ActionPillRow gap={36}><button>Follow Up</button><RevertPill status="available" onRevert={() => {}} /></ActionPillRow>,
    );
    const only = renderToStaticMarkup(<ActionPillRow gap={50}><button>Follow Up</button></ActionPillRow>);
    for (const html of [both, only]) {
      expect(html).toContain("w-max");
      expect(html).toContain("whitespace-nowrap");
      expect(html).toContain("left-1/2");
    }
    expect(both).toContain("top:calc(100% + 18px)");
    expect(both).toContain("translate(-50%, -50%)");
    expect(only).toContain("top:calc(100% + 25px)");
  });
});
