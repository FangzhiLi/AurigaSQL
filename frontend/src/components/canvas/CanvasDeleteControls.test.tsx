import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { ReactFlowProvider } from "@xyflow/react";
import { ThreadNodeCard, type CardData } from "./ThreadNodeCard";
import { FloatingDraftNode, type FloatingDraftData } from "./FloatingDraftNode";

// The model picker pulls in an icon package that plain Node cannot load.
vi.mock("../ModelPicker", () => ({ ModelPicker: () => null }));

function render(node: React.ReactNode) {
  return renderToStaticMarkup(<ReactFlowProvider>{node}</ReactFlowProvider>);
}

function questionCard(extra: Partial<CardData>) {
  const data: CardData = { tn: { id: "n1", kind: "question", body: "How many schools?" }, pulse: false, footer: null, ...extra };
  return render(<ThreadNodeCard {...({ data, selected: false } as unknown as React.ComponentProps<typeof ThreadNodeCard>)} />);
}

function draft(extra: Partial<FloatingDraftData>) {
  const data: FloatingDraftData = { onSubmit: () => {}, ...extra };
  return render(<FloatingDraftNode {...({ data, selected: false } as unknown as React.ComponentProps<typeof FloatingDraftNode>)} />);
}

describe("canvas delete controls", () => {
  it("shows a delete button on a thread's question card when the canvas can delete it", () => {
    expect(questionCard({ onDeleteThread: () => {} })).toContain('aria-label="Delete thread"');
  });

  it("names the follow-ups that go with the thread", () => {
    expect(questionCard({ onDeleteThread: () => {}, deleteFollowUps: 2 })).toContain('title="Delete this thread and its 2 follow-ups"');
  });

  it("shows no delete button without a handler", () => {
    expect(questionCard({})).not.toContain("Delete thread");
  });

  it("lets an open question box be closed", () => {
    expect(draft({ onClose: () => {} })).toContain('aria-label="Close question box"');
    expect(draft({})).not.toContain("Close question box");
  });
});
