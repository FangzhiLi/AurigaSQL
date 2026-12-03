import { describe, expect, it } from "vitest";
import { changedWrites, restoredWrites, withWriteAnswers } from "./writeAnswers";
import type { ThreadNode } from "./buildNodes";
import type { Conversation, WriteSummary } from "../state/types";

function conv(writes: Record<string, WriteSummary>): Conversation {
  return {
    id: "t1", database: "db", databases: ["db"], mode: "agent", canvasWorkId: null, parentThreadId: null, parentNodeId: null,
    title: "q", summary: null, rawEvents: [], timeline: [], pendingQuestion: null, status: "done", turnInFlight: false,
    sseConnected: true, error: null, createdAt: 1, writes, pendingRevert: null, writeRejections: {},
  };
}
const w = (id: string, kind: WriteSummary["kind"], status: WriteSummary["status"], turn = 0): WriteSummary =>
  ({ writeId: id, turn, table: "t", kind, rowCount: 1, rows: [{ before: { id: 1 }, after: null }], status });
const n = (id: string, kind: ThreadNode["kind"], body = "", extra: Partial<ThreadNode> = {}): ThreadNode => ({ id, kind, body, ...extra });

describe("changedWrites", () => {
  it("lists the turn's applied or reverted writes only", () => {
    const c = conv({
      a: w("a", "delete", "applied"), b: w("b", "delete", "reverted"), c: w("c", "delete", "discarded"),
      d: w("d", "update", "applied"), e: w("e", "delete", "applied", 1), f: w("f", "delete", "pending"),
    });
    expect(changedWrites(c, 0).map((x) => x.writeId)).toEqual(["a", "b", "d"]);
    expect(changedWrites(c, 1).map((x) => x.writeId)).toEqual(["e"]);
    expect(changedWrites(c, 2)).toEqual([]);
  });
});

describe("restoredWrites", () => {
  it("lists the writes a revert restored, in the outcome's order, skipping unknown ones", () => {
    const c = conv({ a: w("a", "update", "reverted"), b: w("b", "delete", "reverted") });
    const outcome = { revertId: "r1", turn: 0, writeIds: ["b", "x", "a"], restoredRows: 2, startedByButton: true };
    expect(restoredWrites(c, outcome).map((x) => x.writeId)).toEqual(["b", "a"]);
  });
});

describe("withWriteAnswers", () => {
  it("turns a write turn's closing text into its Final Result card", () => {
    const nodes = [
      n("q0", "question"), n("c0", "write_confirm", "", { refId: "a" }),
      n("t0", "agent_text", "Deleted 1 row from t.", { finalAnswer: true }),
      n("q1", "question"), n("t1", "agent_text", "Hello", { finalAnswer: true }),
    ];
    const out = withWriteAnswers(conv({ a: w("a", "delete", "applied") }), nodes);
    expect(out.map((x) => [x.id, x.kind])).toEqual([["q0", "question"], ["c0", "write_confirm"], ["t0", "answer"], ["q1", "question"], ["t1", "agent_text"]]);
    expect(out[2]!.body).toBe("Deleted 1 row from t.");
  });

  it("keeps an existing answer card and drops the closing text after it", () => {
    const nodes = [
      n("q0", "question"), n("a0", "answer", "SELECT 1", { result: "Query executed, empty result set." }),
      n("t0", "agent_text", "They are gone.", { finalAnswer: true }),
    ];
    const out = withWriteAnswers(conv({ a: w("a", "delete", "applied") }), nodes);
    expect(out.map((x) => x.id)).toEqual(["q0", "a0"]);
  });

  it("leaves turns without an applied write alone", () => {
    const nodes = [n("q0", "question"), n("t0", "agent_text", "Hi", { finalAnswer: true })];
    expect(withWriteAnswers(conv({ a: w("a", "update", "discarded") }), nodes)).toEqual(nodes);
  });

  it("does the same for updates and inserts", () => {
    const nodes = [n("q0", "question"), n("t0", "agent_text", "Updated 1 row in t.", { finalAnswer: true })];
    expect(withWriteAnswers(conv({ a: w("a", "update", "applied") }), nodes).map((x) => x.kind)).toEqual(["question", "answer"]);
  });
});
