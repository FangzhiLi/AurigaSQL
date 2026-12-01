import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ReactFlowProvider } from "@xyflow/react";
import { ThreadNodeCard, type CardData } from "./ThreadNodeCard";
import { RevertedResult } from "../result/WriteNote";

function card(kind: "answer" | "question", reverted?: boolean) {
  const data: CardData = {
    tn: { id: "n1", kind, body: "SELECT 1", result: "a\n1" }, pulse: false, footer: null, reverted,
  };
  return renderToStaticMarkup(
    <ReactFlowProvider>
      <ThreadNodeCard {...({ data, selected: false } as unknown as React.ComponentProps<typeof ThreadNodeCard>)} />
    </ReactFlowProvider>,
  );
}

describe("reverted turn styling", () => {
  it("dims and tags the Final Result card of a reverted turn", () => {
    const html = card("answer", true);
    expect(html).toContain("opacity-60");
    expect(html).toContain("Reverted");
  });
  it("leaves other answer cards and question cards alone", () => {
    expect(card("answer", false)).not.toContain("opacity-60");
    expect(card("answer")).not.toContain("Reverted");
    expect(card("question", true)).not.toContain("opacity-60");
  });
  it("dims and tags a reverted chat result only", () => {
    expect(renderToStaticMarkup(<RevertedResult reverted><i>t</i></RevertedResult>)).toMatch(/opacity-60.*Reverted/);
    expect(renderToStaticMarkup(<RevertedResult reverted={false}><i>t</i></RevertedResult>)).toBe("<i>t</i>");
  });
});
