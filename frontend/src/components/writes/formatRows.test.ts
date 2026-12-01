import { describe, expect, it } from "vitest";
import { changedColumns, formatRows } from "./formatRows";

describe("formatRows", () => {
  it("shows only the changed columns of an update, keyed by the first column", () => {
    const rows = [{ before: { id: 1042, status: "pending", note: "x" }, after: { id: 1042, status: "cancelled", note: "x" } }];
    expect(formatRows("update", rows, ["status"])).toEqual(["#1042 status pending → cancelled"]);
  });

  it("joins several changed columns and prints NULL for missing values", () => {
    const rows = [{ before: { id: 7, a: 1, b: null }, after: { id: 7, a: 2, b: "z" } }];
    expect(formatRows("update", rows, ["a", "b"])).toEqual(["#7 a 1 → 2, b NULL → z"]);
  });

  it("lines inserts and deletes", () => {
    expect(formatRows("insert", [{ before: null, after: { id: 1042, s: "a" } }], [])).toEqual(["#1042 inserted"]);
    expect(formatRows("delete", [{ before: { id: 1042, s: "a" }, after: null }], [])).toEqual(["#1042 deleted"]);
  });

  it("never adds markdown characters", () => {
    const lines = formatRows(
      "update",
      [{ before: { id: 1, status: "a" }, after: { id: 1, status: "b" } }],
      ["status"],
    );
    expect(lines.join("\n")).not.toMatch(/[*`_#>|-]{2}|\*|`|^[-*>]/m);
  });

  it("derives the changed columns from the rows", () => {
    const rows = [
      { before: { id: 1, a: 1, b: 2 }, after: { id: 1, a: 1, b: 3 } },
      { before: { id: 2, a: 1, b: 2 }, after: { id: 2, a: 5, b: 2 } },
    ];
    expect(changedColumns(rows)).toEqual(["b", "a"]); // first-seen order
  });
});
