import { describe, expect, it } from "vitest";
import { reducer } from "../state/reducer";
import { initialState, type AppState, type RevertPlan } from "../state/types";
import type { DataSource } from "../api/bff";
import type { StreamEvent } from "../api/eventStream";
import { isTurnReverted, revertStateForTurn } from "./writeState";

const source = { id: "src1", source_type: "test_write" } as DataSource;
const rows = [{ before: { id: 1, n: "a" }, after: { id: 1, n: "b" } }];

function start(): AppState {
  const s = reducer(initialState, {
    type: "CONVERSATION_STARTED", id: "t1", source, database: "db", databases: ["db"], title: "q", createdAt: 1, mode: "agent",
  });
  return reducer(s, { type: "TURN_SENT", id: "t1" });
}
const conv = (s: AppState) => s.conversations[0];
const send = (s: AppState, event: unknown) =>
  reducer(s, { type: "SSE_EVENT", id: "t1", event: event as StreamEvent, eventIndex: conv(s).rawEvents.length });
const request = (id: string, turn = 1) => ({
  type: "write_confirmation_request", write_id: id, turn, table: "t", kind: "update", row_count: 1, rows,
});
const applied = (id: string, turn = 1) => ({ type: "write_applied", write_id: id, turn, table: "t", kind: "update", row_count: 1 });

describe("revertStateForTurn", () => {
  it("walks none -> waiting -> available -> reverted", () => {
    let s = start();
    expect(revertStateForTurn(conv(s), 1)).toEqual({ status: "none", writeIds: [] });
    s = send(s, request("w1"));
    expect(revertStateForTurn(conv(s), 1).status).toBe("waiting");
    s = send(s, applied("w1"));
    expect(revertStateForTurn(conv(s), 1)).toEqual({ status: "available", writeIds: ["w1"] });
    expect(revertStateForTurn(conv(s), 2).status).toBe("none");
    s = send(s, { type: "write_reverted", write_ids: ["w1"] });
    expect(revertStateForTurn(conv(s), 1).status).toBe("reverted");
  });

  it("is none when the turn's writes were all discarded", () => {
    const s = send(send(start(), request("w1")), { type: "write_discarded", write_id: "w1", reason: "declined" });
    expect(revertStateForTurn(conv(s), 1).status).toBe("none");
  });

  it("is waiting while a pending revert covers the turn", () => {
    let s = send(send(start(), request("w1")), applied("w1"));
    s = reducer(s, {
      type: "REVERT_PLANNED", id: "t1",
      plan: { revertId: "r1", sourceId: "src1", status: "ok", targetIds: [], reason: "", startedByButton: true, answering: false, blockedRows: [], sql: [],
        writes: [{ writeId: "w1", threadLabel: "", table: "t", kind: "update", rows }] },
    });
    expect(revertStateForTurn(conv(s), 1).status).toBe("waiting");
  });

  it("is available while any applied write is unreverted", () => {
    let s = send(send(start(), request("w1")), applied("w1"));
    s = send(send(s, request("w2")), applied("w2"));
    s = send(s, { type: "write_reverted", write_ids: ["w1"] });
    expect(revertStateForTurn(conv(s), 1)).toEqual({ status: "available", writeIds: ["w2"] });
  });
});

describe("revertStateForTurn with plans", () => {
  const plan = (over: Partial<RevertPlan>): RevertPlan => ({
    revertId: "r1", sourceId: "src1", status: "ok", targetIds: [], reason: "", startedByButton: true, answering: false, blockedRows: [], sql: [],
    writes: [{ writeId: "w1", threadLabel: "", table: "t", kind: "update", rows }], ...over,
  });
  const withPlan = (p: RevertPlan) =>
    reducer(send(send(start(), request("w1")), applied("w1")), { type: "REVERT_PLANNED", id: "t1", plan: p });

  it("a blocked plan leaves the button available", () => {
    expect(revertStateForTurn(conv(withPlan(plan({ status: "blocked" }))), 1).status).toBe("available");
  });

  it("a failed plan (error) leaves the button available", () => {
    expect(revertStateForTurn(conv(withPlan(plan({ error: "changed" }))), 1).status).toBe("available");
  });

  it("an answering plan is waiting", () => {
    expect(revertStateForTurn(conv(withPlan(plan({ answering: true }))), 1).status).toBe("waiting");
  });
});

describe("isTurnReverted", () => {
  const w = (id: string, status: "applied" | "reverted" | "discarded" | "pending", turn = 0) =>
    ({ writeId: id, turn, table: "t", kind: "update" as const, rowCount: 1, rows: [], status });
  const c = (writes: Record<string, ReturnType<typeof w>>) => ({ writes, pendingRevert: null } as never);

  it("is false without writes or while an applied write remains", () => {
    expect(isTurnReverted(c({}), 0)).toBe(false);
    expect(isTurnReverted(c({ a: w("a", "reverted"), b: w("b", "applied") }), 0)).toBe(false);
  });
  it("is true when every applied write of the turn is reverted (discarded ones ignored)", () => {
    expect(isTurnReverted(c({ a: w("a", "reverted"), b: w("b", "reverted"), d: w("d", "discarded") }), 0)).toBe(true);
    expect(isTurnReverted(c({ a: w("a", "reverted", 1) }), 0)).toBe(false);
  });
  it("is true for a write another conversation's cascade marked reverted", () => {
    let s = reducer(initialState, {
      type: "CONVERSATION_STARTED", id: "t2", source: { id: "src1", source_type: "test_write" } as never,
      database: "db", databases: ["db"], title: "q", createdAt: 1, mode: "agent",
    });
    s = reducer(s, { type: "WRITES_SYNCED", id: "t2", writes: [w("w9", "applied")] });
    s = reducer(s, { type: "REVERT_SETTLED", id: "other", reverted: true, writeIds: ["w9"], sourceId: "src1", outcome: undefined } as never);
    expect(isTurnReverted(s.conversations[0], 0)).toBe(true);
  });
});
