import { describe, expect, it } from "vitest";
import { reducer } from "./reducer";
import { initialState, type AppState, type RevertPlan, type WriteSummary } from "./types";
import type { DataSource } from "../api/bff";
import type { StreamEvent } from "../api/eventStream";
import { revertStateForTurn } from "../lib/writeState";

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

describe("write events", () => {
  it("tracks a write from request to applied, keeping the preview rows", () => {
    let s = send(start(), request("w1"));
    expect(conv(s).writes.w1).toEqual({ writeId: "w1", turn: 1, table: "t", kind: "update", rowCount: 1, rows, status: "pending" });
    s = send(s, applied("w1"));
    expect(conv(s).writes.w1).toMatchObject({ status: "applied", rows });
  });

  it("keeps write events in rawEvents and shows request cards in the timeline", () => {
    let s = send(start(), request("w1"));
    s = send(s, applied("w1"));
    expect(conv(s).rawEvents.map((e) => e.type)).toEqual(["write_confirmation_request", "write_applied"]);
    expect(conv(s).timeline).toEqual([{ kind: "write_request", writeId: "w1" }]);
  });

  it("marks discarded writes", () => {
    const s = send(send(start(), request("w1")), { type: "write_discarded", write_id: "w1", reason: "declined" });
    expect(conv(s).writes.w1.status).toBe("discarded");
  });

  it("stores a revert request with the conversation's source id", () => {
    const s = send(start(), {
      type: "revert_confirmation_request", revert_id: "r1", status: "cascade",
      writes: [{ write_id: "w1", task_id: "t1", thread_label: "Chat", table: "t", kind: "update", rows }],
    });
    expect(conv(s).pendingRevert).toEqual({
      revertId: "r1", sourceId: "src1", status: "cascade", reason: "", startedByButton: false,
      writes: [{ writeId: "w1", threadLabel: "Chat", table: "t", kind: "update", rows }],
    });
    expect(conv(s).timeline).toEqual([{ kind: "revert_request", revertId: "r1" }]);
  });

  it("write_reverted marks writes reverted and clears the pending revert", () => {
    let s = send(start(), request("w1"));
    s = send(s, applied("w1"));
    s = send(s, {
      type: "revert_confirmation_request", revert_id: "r1", status: "ok",
      writes: [{ write_id: "w1", thread_label: "", table: "t", kind: "update", rows }],
    });
    s = send(s, { type: "write_reverted", write_ids: ["w1"] });
    expect(conv(s).writes.w1.status).toBe("reverted");
    expect(conv(s).pendingRevert).toBeNull();
  });

  it("clears an agent-proposed revert when the agent resumes without reverting", () => {
    let s = send(start(), { type: "revert_confirmation_request", revert_id: "r1", status: "ok", writes: [] });
    s = send(s, { type: "runtime_status", status: "running" });
    expect(conv(s).pendingRevert).toBeNull();
  });

  it("does not reopen a done conversation but still applies trailing write events", () => {
    let s = send(start(), request("w1"));
    s = send(s, { type: "done" });
    expect(conv(s).status).toBe("done");
    s = send(s, { type: "write_discarded", write_id: "w1", reason: "cancelled" });
    expect(conv(s).status).toBe("done");
    expect(conv(s).turnInFlight).toBe(false);
    expect(conv(s).writes.w1.status).toBe("discarded");
  });

  it("ignores replayed write events by index", () => {
    const s = send(start(), request("w1"));
    const again = reducer(s, { type: "SSE_EVENT", id: "t1", event: request("w1") as unknown as StreamEvent, eventIndex: 0 });
    expect(again).toBe(s);
  });
});

describe("write actions", () => {
  const summary = (id: string, turn: number, status: WriteSummary["status"]): WriteSummary =>
    ({ writeId: id, turn, table: "t", kind: "update", rowCount: 1, rows, status });

  it("WRITES_SYNCED restores a pending write after reload", () => {
    const s = reducer(start(), { type: "WRITES_SYNCED", id: "t1", writes: [summary("w1", 1, "pending")] });
    expect(revertStateForTurn(conv(s), 1).status).toBe("waiting");
  });

  it("a button-started revert leaves rawEvents unchanged", () => {
    let s = send(start(), request("w1"));
    const before = conv(s).rawEvents.length;
    const plan: RevertPlan = { revertId: "r1", sourceId: "src1", status: "ok", writes: [], reason: "", startedByButton: true };
    s = reducer(s, { type: "REVERT_PLANNED", id: "t1", plan });
    expect(conv(s).rawEvents).toHaveLength(before);
    expect(conv(s).pendingRevert).toEqual(plan);
  });

  it("REVERT_SETTLED marks writes reverted only when reverted", () => {
    let s = reducer(start(), { type: "WRITES_SYNCED", id: "t1", writes: [summary("w1", 1, "applied")] });
    const plan: RevertPlan = {
      revertId: "r1", sourceId: "src1", status: "ok", reason: "", startedByButton: true,
      writes: [{ writeId: "w1", threadLabel: "", table: "t", kind: "update", rows }],
    };
    s = reducer(s, { type: "REVERT_PLANNED", id: "t1", plan });
    const cancelled = reducer(s, { type: "REVERT_SETTLED", id: "t1", writeIds: ["w1"], reverted: false });
    expect(conv(cancelled).writes.w1.status).toBe("applied");
    expect(conv(cancelled).pendingRevert).toBeNull();
    const done = reducer(s, { type: "REVERT_SETTLED", id: "t1", writeIds: ["w1"], reverted: true });
    expect(conv(done).writes.w1.status).toBe("reverted");
    expect(conv(done).pendingRevert).toBeNull();
  });
});
