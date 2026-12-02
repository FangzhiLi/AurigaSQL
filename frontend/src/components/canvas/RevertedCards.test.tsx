import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ReactFlowProvider } from "@xyflow/react";
import { ThreadNodeCard, type CardData } from "./ThreadNodeCard";
import { RevertedResult } from "../result/WriteNote";

function card(kind: "answer" | "question", reverted?: boolean, change?: CardData["change"]) {
  const data: CardData = {
    tn: { id: "n1", kind, body: "SELECT 1", result: "a\n1" }, pulse: false, footer: null, reverted, change,
  };
  return renderToStaticMarkup(
    <ReactFlowProvider>
      <ThreadNodeCard {...({ data, selected: false } as unknown as React.ComponentProps<typeof ThreadNodeCard>)} />
    </ReactFlowProvider>,
  );
}

describe("reverted turn styling", () => {
  it("dims the Final Result card of a reverted turn and shows its chip", () => {
    const html = card("answer", true, { state: "reverted", rows: 3, tables: ["orders"] });
    expect(html).toContain("opacity-60");
    expect(html).toContain("Reverted · 3 rows restored");
  });
  it("shows a changed-data chip on the Final Result card of a round that wrote", () => {
    expect(card("answer", false, { state: "changed", rows: 3, tables: ["orders"] })).toContain("Changed data · 3 rows in orders");
  });
  it("leaves other answer cards and question cards alone", () => {
    expect(card("answer", false)).not.toContain("opacity-60");
    expect(card("answer")).not.toContain("Reverted");
    expect(card("question", true)).not.toContain("opacity-60");
  });
  it("dims a reverted chat result only", () => {
    expect(renderToStaticMarkup(<RevertedResult reverted><i>t</i></RevertedResult>)).toBe('<div class="opacity-60"><i>t</i></div>');
    expect(renderToStaticMarkup(<RevertedResult reverted={false}><i>t</i></RevertedResult>)).toBe("<i>t</i>");
  });
});
