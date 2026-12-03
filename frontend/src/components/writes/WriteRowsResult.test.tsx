import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DeletedRowsResult, DELETED_PREVIEW_ROWS } from "./DeletedRowsResult";
import type { WriteSummary } from "../../state/types";

const del = (count: number): WriteSummary => ({
  writeId: "W1", turn: 0, table: "satscores", kind: "delete", rowCount: count, status: "applied", pk: ["cds"],
  rows: Array.from({ length: count }, (_, i) => ({ before: { cds: `c${i}`, sname: `School ${i}` }, after: null })),
});
const text = (html: string) => html.replace(/<[^>]+>/g, " ");

describe("DeletedRowsResult", () => {
  it("titles the deleted rows and strikes them through", () => {
    const html = renderToStaticMarkup(<DeletedRowsResult writes={[del(3)]} variant="chat" />);
    expect(text(html)).toContain("Deleted rows");
    expect(text(html)).toContain("3 rows");
    expect(html).toContain("<s");
    expect(html).toContain("School 2");
    expect(html).not.toContain("Show all");
  });

  it("shows the first rows of a long delete and offers the rest", () => {
    const html = renderToStaticMarkup(<DeletedRowsResult writes={[del(182)]} variant="canvas" />);
    expect(html).toContain(`School ${DELETED_PREVIEW_ROWS - 1}`);
    expect(html).not.toContain(`School ${DELETED_PREVIEW_ROWS}<`);
    expect(text(html)).toContain("Show all 182 rows");
  });

  it("labels each table when one turn deleted from several", () => {
    const other = { ...del(1), writeId: "W2", table: "frpm" };
    const html = text(renderToStaticMarkup(<DeletedRowsResult writes={[del(2), other]} variant="chat" />));
    expect(html).toContain("satscores");
    expect(html).toContain("frpm");
  });
});
