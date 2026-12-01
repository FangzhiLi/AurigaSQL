import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { RevertPill, pillRowStyle } from "./RevertPill";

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
});
