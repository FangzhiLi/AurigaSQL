import { describe, expect, it } from "vitest";
import { splitErrorCode, withErrorCode } from "./errorCode";

describe("error codes", () => {
  it("splits a trailing status code off a message", () => {
    expect(splitErrorCode(withErrorCode("AurigaSQL ran into a problem. Please try again.", 524))).toEqual({
      text: "AurigaSQL ran into a problem. Please try again.",
      code: "524",
    });
  });

  it("leaves other messages whole", () => {
    expect(splitErrorCode("SQL Error: no such column (Error 1)")).toEqual({ text: "SQL Error: no such column (Error 1)", code: null });
  });
});
