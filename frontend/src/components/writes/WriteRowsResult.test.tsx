import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { WriteRowsResult, PREVIEW_ROWS } from "./WriteRowsResult";
import type { WriteSummary } from "../../state/types";

const del = (count: number): WriteSummary => ({
  writeId: "W1", turn: 0, table: "satscores", kind: "delete", rowCount: count, status: "applied", pk: ["cds"],
  rows: Array.from({ length: count }, (_, i) => ({ before: { cds: `c${i}`, sname: `School ${i}` }, after: null })),
});
const text = (html: string) => html.replace(/<[^>]+>/g, " ");

describe("WriteRowsResult", () => {
  it("titles the deleted rows and strikes them through", () => {
    const html = renderToStaticMarkup(<WriteRowsResult writes={[del(3)]} variant="chat" />);
    expect(text(html)).toContain("Deleted rows");
    expect(text(html)).toContain("3 rows");
    expect(html).toContain("<s");
    expect(html).toContain("School 2");
    expect(html).not.toContain("Show all");
  });

  it("shows the first rows of a long delete and offers the rest", () => {
    const html = renderToStaticMarkup(<WriteRowsResult writes={[del(182)]} variant="canvas" />);
    expect(html).toContain(`School ${PREVIEW_ROWS - 1}`);
    expect(html).not.toContain(`School ${PREVIEW_ROWS}<`);
    expect(text(html)).toContain("Show all 182 rows");
  });

  it("labels each table when one turn deleted from several", () => {
    const other = { ...del(1), writeId: "W2", table: "frpm" };
    const html = text(renderToStaticMarkup(<WriteRowsResult writes={[del(2), other]} variant="chat" />));
    expect(html).toContain("satscores");
    expect(html).toContain("frpm");
  });
});

describe("WriteRowsResult for updates and inserts", () => {
  it("shows an update as before → after under \"Updated rows\"", () => {
    const upd: WriteSummary = {
      writeId: "W3", turn: 0, table: "satscores", kind: "update", rowCount: 1, status: "applied", pk: ["cds"],
      rows: [{ before: { cds: "c1", NumTstTakr: 30 }, after: { cds: "c1", NumTstTakr: 27 } }],
    };
    const html = renderToStaticMarkup(<WriteRowsResult writes={[upd]} variant="chat" />);
    expect(text(html)).toContain("Updated rows");
    expect(text(html)).toContain("1 row");
    expect(html).toContain("→");
    expect(html).toContain(">30<");
    expect(html).toContain(">27<");
  });

  it("shows an insert under \"Added rows\" and mixed kinds under \"Changed rows\"", () => {
    const ins: WriteSummary = {
      writeId: "W4", turn: 0, table: "schools", kind: "insert", rowCount: 1, status: "applied", pk: ["CDSCode"],
      rows: [{ before: null, after: { CDSCode: "x", School: "Bayview" } }],
    };
    expect(text(renderToStaticMarkup(<WriteRowsResult writes={[ins]} variant="chat" />))).toContain("Added rows");
    expect(text(renderToStaticMarkup(<WriteRowsResult writes={[ins, del(1)]} variant="chat" />))).toContain("Changed rows");
  });
});

describe("WriteRowsResult for a revert", () => {
  it("shows the rows a revert restored, read backwards, under \"Restored rows\"", () => {
    const upd: WriteSummary = {
      writeId: "W5", turn: 0, table: "orders", kind: "update", rowCount: 1, status: "reverted", pk: ["id"],
      rows: [{ before: { id: 3, status: "pending" }, after: { id: 3, status: "cancelled" } }],
    };
    const html = renderToStaticMarkup(<WriteRowsResult writes={[upd]} variant="canvas" restore />);
    expect(text(html)).toContain("Restored rows");
    expect(html.indexOf("cancelled")).toBeLessThan(html.indexOf("pending"));
  });

  it("shows a reverted delete as rows that came back, not struck through", () => {
    const html = renderToStaticMarkup(<WriteRowsResult writes={[{ ...del(2), status: "reverted" }]} variant="chat" restore />);
    expect(text(html)).toContain("Restored rows");
    expect(html).toContain("School 1");
    expect(html).not.toMatch(/<s[ >]/);
  });
});
