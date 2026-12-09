import { describe, expect, it } from "vitest";
import { canFollowUpFrom } from "./followUpCards";
import type { Conversation, WriteSummary } from "../state/types";
import type { ThreadNode } from "./buildNodes";

function write(status: WriteSummary["status"], reason?: string): WriteSummary {
  return {
    writeId: "w1", turn: 0, table: "schools", kind: "update", rowCount: 1, status, reason, pk: ["CDSCode"],
    rows: [{ before: { CDSCode: "011", City: "Newark" }, after: { CDSCode: "011", City: "Newark Test" } }],
  };
}

function conv(extra: Partial<Conversation> = {}): Conversation {
  return {
    id: "C", database: "db", databases: ["db"], mode: "workspace", canvasWorkId: "work", parentThreadId: null,
    parentNodeId: null, title: "q", summary: null, rawEvents: [], timeline: [], pendingQuestion: null, status: "done",
    turnInFlight: false, sseConnected: true, error: null, createdAt: 1, writes: { w1: write("applied") },
    pendingRevert: null, ...extra,
  };
}

const node = (n: ThreadNode) => n;
const writeCard: ThreadNode = { id: "n4", kind: "write_confirm", body: "", refId: "w1" };
const revertCard: ThreadNode = { id: "revert-outcome-r1", kind: "revert_confirm", body: "", refId: "r1", wide: true };
const reverted = { revertId: "r1", turn: 0, writeIds: ["w1"], restoredRows: 1, startedByButton: true };

describe("canFollowUpFrom", () => {
  it("keeps Follow Up on questions, tools, agent questions and answers", () => {
    for (const kind of ["question", "tool", "agent_question", "answer"] as const) {
      expect(canFollowUpFrom(conv(), node({ id: "n", kind, body: "" }), false)).toBe(true);
    }
    expect(canFollowUpFrom(conv(), node({ id: "n", kind: "thinking", body: "" }), true)).toBe(false);
  });

  it("offers Follow Up on a revert that went through", () => {
    const c = conv({ writes: { w1: write("reverted") }, revertOutcomes: [reverted] });
    expect(canFollowUpFrom(c, revertCard, true)).toBe(true);
  });

  it("not on a revert card that still asks", () => {
    const c = conv({ pendingRevert: { revertId: "r1" } as Conversation["pendingRevert"] });
    expect(canFollowUpFrom(c, node({ ...revertCard, asking: true, wide: false }), true)).toBe(false);
  });

  it("not on a write card that still asks", () => {
    const c = conv({ writes: { w1: write("pending") }, status: "active" });
    expect(canFollowUpFrom(c, { ...writeCard, asking: true }, true)).toBe(false);
  });

  it("offers Follow Up on a settled write card only when it ends a finished thread", () => {
    const declined = conv({ writes: { w1: write("discarded", "declined") } });
    expect(canFollowUpFrom(declined, writeCard, true)).toBe(true);
    // An applied write has its Final Result card right below it.
    expect(canFollowUpFrom(conv(), writeCard, false)).toBe(false);
    expect(canFollowUpFrom({ ...declined, status: "active" }, writeCard, true)).toBe(false);
  });

  it("never on a provisional thread", () => {
    expect(canFollowUpFrom(conv({ provisional: true }), node({ id: "n", kind: "answer", body: "" }), true)).toBe(false);
  });
});
