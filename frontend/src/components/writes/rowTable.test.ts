import { describe, expect, it } from "vitest";
import { diffTable, restoredLine, rowsLabel, writeAction, writeDone, writeQuestion } from "./rowTable";

describe("diffTable", () => {
  it("shows the changed columns of updated rows as before and after", () => {
    const t = diffTable("update", [
      { before: { id: 3, status: "pending", note: "x" }, after: { id: 3, status: "cancelled", note: "x" } },
      { before: { id: 6, status: "pending", note: "y" }, after: { id: 6, status: "cancelled", note: "y" } },
    ]);
    expect(t.keyHeader).toBe("id");
    expect(t.columns).toEqual(["status"]);
    expect(t.rows).toEqual([
      { key: "3", change: "update", cells: [{ before: "pending", after: "cancelled" }] },
      { key: "6", change: "update", cells: [{ before: "pending", after: "cancelled" }] },
    ]);
  });

  it("keeps a column unchanged in one row as a plain value", () => {
    const t = diffTable("update", [
      { before: { id: 1, a: 1, b: 1 }, after: { id: 1, a: 2, b: 1 } },
      { before: { id: 2, a: 1, b: 1 }, after: { id: 2, a: 1, b: 5 } },
    ]);
    expect(t.columns).toEqual(["a", "b"]);
    expect(t.rows[0]!.cells).toEqual([{ before: "1", after: "2" }, { after: "1" }]);
  });

  it("lists every column of inserted and deleted rows, keyed by the primary key", () => {
    const ins = diffTable("insert", [{ before: null, after: { name: "Cy", customer_id: 8, amount: { $decimal: "9.50" } } }], ["customer_id"]);
    expect(ins.keyHeader).toBe("customer_id");
    expect(ins.columns).toEqual(["name", "amount"]);
    expect(ins.rows[0]).toEqual({ key: "8", change: "insert", cells: [{ after: "Cy" }, { after: "9.50" }] });
    const del = diffTable("delete", [{ before: { id: 5, status: null }, after: null }]);
    expect(del.rows[0]).toEqual({ key: "5", change: "delete", cells: [{ before: "NULL" }] });
  });

  it("joins a composite key", () => {
    const t = diffTable("update", [{ before: { a: 1, b: 2, v: 0 }, after: { a: 1, b: 2, v: 1 } }], ["a", "b"]);
    expect(t.keyHeader).toBe("a/b");
    expect(t.rows[0]!.key).toBe("1/2");
  });
});

describe("write copy", () => {
  it("asks a question naming the action, rows and table", () => {
    expect(writeQuestion("update", 3, "orders")).toBe("Update 3 rows in orders?");
    expect(writeQuestion("insert", 1, "orders")).toBe("Add 1 row to orders?");
    expect(writeQuestion("delete", 2, "orders")).toBe("Delete 2 rows from orders?");
    expect(writeAction("update", 3)).toBe("Update 3 rows");
    expect(writeAction("delete", 1)).toBe("Delete 1 row");
    expect(rowsLabel(0)).toBe("0 rows");
    expect(writeDone("update", 3, "orders")).toBe("Updated 3 rows in orders");
    expect(writeDone("insert", 1, "orders")).toBe("Added 1 row to orders");
    expect(writeDone("delete", 2, "orders")).toBe("Deleted 2 rows from orders");
    expect(restoredLine(3)).toBe("3 rows restored");
  });
});
