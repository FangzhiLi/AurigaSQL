import { describe, expect, it } from "vitest";
import { confirmNodesFor, revertPlacement } from "./confirmNodes";
import { buildRounds } from "./buildRounds";
import type { ThreadNode } from "./buildNodes";
import type { Conversation, RevertPlan } from "../state/types";
import type { TimelineEvent } from "./buildTimeline";

function conv(timeline: TimelineEvent[], extra: Partial<Conversation> = {}): Conversation {
  return {
    id: "t1", database: "db1", databases: ["db1"], mode: "agent", canvasWorkId: null, parentThreadId: null,
    parentNodeId: null, title: "Q1", summary: null, rawEvents: [], timeline, pendingQuestion: null, status: "done",
    turnInFlight: false, sseConnected: true, error: null, createdAt: 1, writes: {}, pendingRevert: null, ...extra,
  };
}
const plan = (over: Partial<RevertPlan> = {}): RevertPlan => ({
  revertId: "r1", sourceId: "s", status: "ok", targetIds: [], writes: [], reason: "", startedByButton: false,
  blockedRows: [], sql: [], answering: false, ...over,
});
const write = { writeId: "w1", turn: 0, table: "t", kind: "update" as const, rowCount: 1, rows: [], status: "pending" as const };
const node = (id: string, kind: ThreadNode["kind"], refId?: string): ThreadNode => ({ id, kind, body: "", refId });

describe("confirmNodesFor", () => {
  it("skips confirm nodes whose write is unknown or whose plan is not current", () => {
    const nodes = [node("n0", "question"), node("n1", "write_confirm", "w1"), node("n2", "write_confirm", "gone"), node("n3", "revert_confirm", "old")];
    const out = confirmNodesFor(conv([], { writes: { w1: write }, pendingRevert: plan({ revertId: "r2" }) }), nodes);
    expect(out.map((n) => n.id)).toEqual(["n0", "n1", "pending-revert"]);
  });

  it("keeps the node of the current plan and adds no synthetic one", () => {
    const nodes = [node("n0", "question"), node("n1", "revert_confirm", "r1")];
    expect(confirmNodesFor(conv([], { pendingRevert: plan() }), nodes).map((n) => n.id)).toEqual(["n0", "n1"]);
  });

  it("adds a synthetic node for a button-started plan", () => {
    const out = confirmNodesFor(conv([], { pendingRevert: plan({ startedByButton: true }) }), [node("n0", "question")]);
    expect(out[1]).toMatchObject({ id: "pending-revert", kind: "revert_confirm", refId: "r1" });
  });
});

describe("confirmNodesFor with settled reverts", () => {
  const outcome = (over = {}) => ({ revertId: "r1", turn: 0, writeIds: ["w1"], restoredRows: 2, startedByButton: false, ...over });

  it("keeps an agent-asked revert node once its revert settled", () => {
    const nodes = [node("n0", "question"), node("n1", "revert_confirm", "r1"), node("n2", "revert_confirm", "r9")];
    expect(confirmNodesFor(conv([], { revertOutcomes: [outcome()] }), nodes).map((n) => n.id)).toEqual(["n0", "n1"]);
  });

  it("puts a button-started outcome at the end of the round it settled in", () => {
    const nodes = [node("q0", "question"), node("a0", "answer"), node("q1", "question"), node("a1", "answer")];
    const out = confirmNodesFor(conv([], { revertOutcomes: [outcome({ startedByButton: true, turn: 0 })] }), nodes);
    expect(out.map((n) => n.id)).toEqual(["q0", "a0", "revert-outcome-r1", "q1", "a1"]);
    expect(out[2]).toMatchObject({ kind: "revert_confirm", refId: "r1" });
    const last = confirmNodesFor(conv([], { revertOutcomes: [outcome({ startedByButton: true, turn: 1 })] }), nodes);
    expect(last.map((n) => n.id)).toEqual(["q0", "a0", "q1", "a1", "revert-outcome-r1"]);
  });

  it("loads conversations saved before outcomes existed", () => {
    const nodes = [node("n0", "question"), node("n1", "revert_confirm", "r1")];
    const legacy = conv([]);
    delete (legacy as Partial<Conversation>).revertOutcomes;
    expect(confirmNodesFor(legacy, nodes).map((n) => n.id)).toEqual(["n0"]);
  });
});

describe("revertPlacement", () => {
  const timeline: TimelineEvent[] = [
    { kind: "write_request", writeId: "w1" },
    { kind: "user_msg", text: "Q2" },
    { kind: "revert_request", revertId: "r1" },
    { kind: "user_msg", text: "Q3" },
  ];
  const rounds = buildRounds(conv(timeline));

  it("puts an agent-requested plan in the round that asked for it", () => {
    expect(revertPlacement(plan(), rounds)).toEqual({ round: 1, afterProducts: false });
  });

  it("puts a button-started plan after the last round's products", () => {
    expect(revertPlacement(plan({ revertId: "x", startedByButton: true }), rounds)).toEqual({ round: 2, afterProducts: true });
  });

  it("places nothing without a plan or a matching round", () => {
    expect(revertPlacement(null, rounds)).toBeNull();
    expect(revertPlacement(plan({ revertId: "x" }), rounds)).toBeNull();
  });
});

describe("confirmNodesFor asking flag", () => {
  it("marks a pending write and the current plan as asking, settled ones not", () => {
    const nodes = [node("n0", "question"), node("n1", "write_confirm", "w1"), node("n2", "write_confirm", "w2")];
    const writes = { w1: write, w2: { ...write, writeId: "w2", status: "applied" as const } };
    const out = confirmNodesFor(conv([], { writes, pendingRevert: plan() }), nodes);
    expect(out.map((n) => [n.id, !!n.asking])).toEqual([["n0", false], ["n1", true], ["n2", false], ["pending-revert", true]]);
  });
});

describe("confirmNodesFor wide flag", () => {
  const outcome = { revertId: "r1", turn: 0, writeIds: ["w1"], restoredRows: 1, startedByButton: true };
  const reverted = { ...write, status: "reverted" as const, rows: [{ before: { id: 1, s: "a" }, after: { id: 1, s: "b" } }] };

  it("widens a settled revert whose restored rows are known, so they show as a table", () => {
    const out = confirmNodesFor(conv([], { writes: { w1: reverted }, revertOutcomes: [outcome] }), [node("q0", "question")]);
    expect(out.map((n) => [n.id, !!n.wide, !!n.asking])).toEqual([["q0", false, false], ["revert-outcome-r1", true, false]]);
  });

  it("keeps a settled revert narrow when its writes are unknown", () => {
    const out = confirmNodesFor(conv([], { revertOutcomes: [outcome] }), [node("q0", "question")]);
    expect(out.find((n) => n.id === "revert-outcome-r1")?.wide).toBeFalsy();
  });
});
