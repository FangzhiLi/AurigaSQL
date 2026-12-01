import { describe, expect, it } from "vitest";
import { changedColumns, formatRows, rowKey } from "./formatRows";

describe("formatRows", () => {
  it("shows only the changed columns of an update, keyed by the first column", () => {
    const rows = [{ before: { id: 1042, status: "pending", note: "x" }, after: { id: 1042, status: "cancelled", note: "x" } }];
    expect(formatRows("update", rows, ["status"])).toEqual(["#1042 status pending → cancelled"]);
  });

  it("joins several changed columns and prints NULL for missing values", () => {
    const rows = [{ before: { id: 7, a: 1, b: null }, after: { id: 7, a: 2, b: "z" } }];
    expect(formatRows("update", rows, ["a", "b"])).toEqual(["#7 a 1 → 2, b NULL → z"]);
  });

  it("unwraps decimal and timestamp tags", () => {
    const rows = [{
      before: { id: 1, price: { $decimal: "12.50" }, at: { $ts: "2026-01-02T03:04:05+00:00" } },
      after: { id: 1, price: { $decimal: "13.00" }, at: { $ts: "2026-01-02T03:04:05+00:00" } },
    }];
    expect(changedColumns(rows)).toEqual(["price"]);
    expect(formatRows("update", rows, ["price", "at"])).toEqual(["#1 price 12.50 → 13.00"]);
    expect(formatRows("insert", [{ before: null, after: { id: { $decimal: "5" } } }], [])).toEqual(["#5 inserted"]);
  });

  it("shows what an insert writes and what a delete removes", () => {
    expect(formatRows("insert", [{ before: null, after: { id: 31, status: "new", amount: { $decimal: "9.50" }, note: null } }], []))
      .toEqual(["#31 inserted: status new, amount 9.50, note NULL"]);
    expect(formatRows("delete", [{ before: { id: 5, status: "done", at: { $ts: "2024-01-02T03:04:05" } }, after: null }], []))
      .toEqual(["#5 deleted: status done, at 2024-01-02T03:04:05"]);
  });

  it("keys rows by the primary key columns, not the first JSON key", () => {
    // Postgres to_jsonb orders keys shortest name first, so `name` comes before `customer_id`.
    const pk = ["customer_id"];
    const update = [{ before: { name: "Ann", customer_id: 7 }, after: { name: "Bo", customer_id: 7 } }];
    expect(formatRows("update", update, ["name"], pk)).toEqual(["#7 name Ann → Bo"]);
    expect(formatRows("insert", [{ before: null, after: { name: "Cy", customer_id: 8 } }], [], pk))
      .toEqual(["#8 inserted: name Cy"]);
    expect(formatRows("delete", [{ before: { name: "Ann", customer_id: 7 }, after: null }], [], pk))
      .toEqual(["#7 deleted: name Ann"]);
  });

  it("joins a composite key with a slash", () => {
    const row = { qty: 2, order_id: 10, line_no: 3 };
    expect(rowKey(row, ["order_id", "line_no"])).toBe("#10/3");
    expect(formatRows("delete", [{ before: row, after: null }], [], ["order_id", "line_no"])).toEqual(["#10/3 deleted: qty 2"]);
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
