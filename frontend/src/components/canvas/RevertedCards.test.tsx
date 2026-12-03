import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ReactFlowProvider } from "@xyflow/react";
import { ThreadNodeCard, type CardData } from "./ThreadNodeCard";
import { RoundFrame } from "../result/WriteNote";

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
  it("dims and stripes the Final Result card of a reverted turn and tags it", () => {
    const html = card("answer", true, { state: "reverted", rows: 3, tables: ["orders"], kinds: ["update"] });
    expect(html).toContain("opacity-60");
    expect(html).toContain("reverted-stripes");
    expect(html).toContain(">Reverted</span>");
  });
  it("tags the Final Result card of a round that changed data with what it did", () => {
    const html = card("answer", false, { state: "changed", rows: 3, tables: ["orders"], kinds: ["update"] });
    expect(html).toContain(">Updated 3 rows</span>");
    expect(html).not.toContain("reverted-stripes");
  });
  it("leaves other answer cards and question cards alone", () => {
    expect(card("answer", false)).not.toContain("opacity-60");
    expect(card("answer")).not.toContain("Reverted");
    expect(card("question", true)).not.toContain("opacity-60");
  });
  it("frames a chat round by what it did to the data", () => {
    const plain = renderToStaticMarkup(<RoundFrame change={null}><i>t</i></RoundFrame>);
    expect(plain).toBe('<div class="flex flex-col gap-3"><i>t</i></div>');
    const changed = renderToStaticMarkup(<RoundFrame change={{ state: "changed", rows: 3, tables: ["orders"], kinds: ["update"] }}><i>t</i></RoundFrame>);
    expect(changed).toContain("bg-accent-soft/40");
    expect(changed).not.toContain("Reverted");
    const reverted = renderToStaticMarkup(<RoundFrame change={{ state: "reverted", rows: 3, tables: ["orders"], kinds: ["update"] }}><i>t</i></RoundFrame>);
    expect(reverted).toContain("reverted-stripes");
    expect(reverted).toContain("border-dashed");
    expect(reverted).toMatch(/>Reverted<\/span>.*opacity-60.*<i>t<\/i>/);
  });
});
