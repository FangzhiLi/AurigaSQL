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
      type: "revert_confirmation_request", revert_id: "r1", status: "cascade", target_ids: ["w1"],
      writes: [{ write_id: "w1", task_id: "t1", thread_label: "Chat", table: "t", kind: "update", rows }],
    });
    expect(conv(s).pendingRevert).toEqual({
      revertId: "r1", sourceId: "src1", status: "cascade", targetIds: ["w1"], reason: "", startedByButton: false, answering: false, blockedRows: [], sql: [],
      writes: [{ writeId: "w1", threadLabel: "Chat", table: "t", kind: "update", rows }],
    });
    expect(conv(s).timeline).toEqual([{ kind: "revert_request", revertId: "r1" }]);
  });

  it("an SSE cascade request carries its targets so the card counts later writes", () => {
    const w = (id: string) => ({ write_id: id, thread_label: id, table: "t", kind: "update", rows });
    const s = send(start(), {
      type: "revert_confirmation_request", revert_id: "r1", status: "cascade", target_ids: ["w1", "w2"],
      writes: [w("w3"), w("w2"), w("w1")],
    });
    const plan = conv(s).pendingRevert!;
    expect(plan.targetIds).toEqual(["w1", "w2"]);
    expect(plan.writes.length - plan.targetIds.length).toBe(1);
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
    const plan: RevertPlan = { revertId: "r1", sourceId: "src1", status: "ok", targetIds: [], writes: [], reason: "", startedByButton: true, answering: false, blockedRows: [], sql: [] };
    s = reducer(s, { type: "REVERT_PLANNED", id: "t1", plan });
    expect(conv(s).rawEvents).toHaveLength(before);
    expect(conv(s).pendingRevert).toEqual(plan);
  });

  it("REVERT_SETTLED marks writes reverted only when reverted", () => {
    let s = reducer(start(), { type: "WRITES_SYNCED", id: "t1", writes: [summary("w1", 1, "applied")] });
    const plan: RevertPlan = {
      revertId: "r1", sourceId: "src1", status: "ok", targetIds: [], reason: "", startedByButton: true, answering: false, blockedRows: [], sql: [],
      writes: [{ writeId: "w1", threadLabel: "", table: "t", kind: "update", rows }],
    };
    s = reducer(s, { type: "REVERT_PLANNED", id: "t1", plan });
    const cancelled = reducer(s, { type: "REVERT_SETTLED", id: "t1", sourceId: "src1", writeIds: ["w1"], reverted: false });
    expect(conv(cancelled).writes.w1.status).toBe("applied");
    expect(conv(cancelled).pendingRevert).toBeNull();
    const done = reducer(s, { type: "REVERT_SETTLED", id: "t1", sourceId: "src1", writeIds: ["w1"], reverted: true });
    expect(conv(done).writes.w1.status).toBe("reverted");
    expect(conv(done).pendingRevert).toBeNull();
  });
});

const blockedRow = { table: "t", key: { id: 1 }, expected: { id: 1, n: "b" }, current: { id: 1, n: "x" }, found_by_write: null };
const buttonPlan = (over: Partial<RevertPlan> = {}): RevertPlan => ({
  revertId: "r1", sourceId: "src1", status: "ok", targetIds: [], reason: "", startedByButton: true, answering: false,
  blockedRows: [], sql: [], writes: [{ writeId: "w1", threadLabel: "", table: "t", kind: "update", rows }], ...over,
});

describe("fix round 1", () => {
  it("an agent-started revert_blocked becomes a blocked plan with a synthetic id and a timeline item", () => {
    let s = send(send(start(), request("w1")), applied("w1"));
    s = send(s, { type: "revert_blocked", write_ids: ["w1", "w2"], reason: "changed outside", rows: [blockedRow], sql: ["UPDATE t"] });
    expect(conv(s).pendingRevert).toMatchObject({
      revertId: "blocked:w1,w2", status: "blocked", startedByButton: false, reason: "changed outside",
      sql: ["UPDATE t"], blockedRows: [{ table: "t", key: { id: 1 }, expected: { id: 1, n: "b" }, current: { id: 1, n: "x" }, foundByWrite: null }],
    });
    expect(conv(s).timeline.at(-1)).toEqual({ kind: "revert_request", revertId: "blocked:w1,w2" });
    // a later running status must not wipe the blocked card
    s = send(s, { type: "runtime_status", status: "running" });
    expect(conv(s).pendingRevert?.status).toBe("blocked");
  });

  it("DISMISS_REVERT clears a blocked plan but not a live one", () => {
    let s = reducer(start(), { type: "REVERT_PLANNED", id: "t1", plan: buttonPlan({ status: "blocked" }) });
    expect(conv(reducer(s, { type: "DISMISS_REVERT", id: "t1" })).pendingRevert).toBeNull();
    s = reducer(s, { type: "REVERT_PLANNED", id: "t1", plan: buttonPlan() });
    expect(conv(reducer(s, { type: "DISMISS_REVERT", id: "t1" })).pendingRevert).not.toBeNull();
  });

  it("REVERT_ANSWERING and REVERT_FAILED update the plan", () => {
    let s = reducer(start(), { type: "REVERT_PLANNED", id: "t1", plan: buttonPlan() });
    s = reducer(s, { type: "REVERT_ANSWERING", id: "t1", answering: true });
    expect(conv(s).pendingRevert?.answering).toBe(true);
    s = reducer(s, { type: "REVERT_FAILED", id: "t1", message: "changed" });
    expect(conv(s).pendingRevert).toMatchObject({ answering: false, error: "changed" });
  });

  it("SYNC_SESSION_STATE folds write events from the snapshot into write state", () => {
    const events = [request("w1"), applied("w1"), { type: "write_reverted", write_ids: ["w1"] }];
    const s = reducer(start(), { type: "SYNC_SESSION_STATE", id: "t1", state: { agent_events: events } });
    expect(conv(s).writes.w1).toMatchObject({ status: "reverted", turn: 1 });
  });

  it("SYNC_AGENT_EVENTS folds only the newly added events and never lowers a status", () => {
    let s = send(send(start(), request("w1")), applied("w1"));
    const events = [...conv(s).rawEvents, { type: "write_reverted", write_ids: ["w1"] }] as never[];
    s = reducer(s, { type: "SYNC_AGENT_EVENTS", id: "t1", events });
    expect(conv(s).writes.w1.status).toBe("reverted");
  });

  it("WRITES_SYNCED does not let an older snapshot overwrite a newer event", () => {
    let s = send(send(start(), request("w1")), applied("w1"));
    s = send(s, { type: "write_reverted", write_ids: ["w1"] });
    const old: WriteSummary = { writeId: "w1", turn: 1, table: "t", kind: "update", rowCount: 1, rows, status: "applied" };
    const other: WriteSummary = { ...old, writeId: "w2", status: "pending" };
    s = reducer(s, { type: "WRITES_SYNCED", id: "t1", writes: [old, other] });
    expect(conv(s).writes.w1.status).toBe("reverted");
    expect(conv(s).writes.w2.status).toBe("pending");
  });

  it("WRITES_SYNCED keeps writes the snapshot does not list and takes a higher status", () => {
    let s = send(start(), request("w1"));
    s = send(s, request("w2"));
    s = reducer(s, { type: "WRITES_SYNCED", id: "t1", writes: [{ writeId: "w1", turn: 1, table: "t", kind: "update", rowCount: 1, rows, status: "applied" }] });
    expect(conv(s).writes.w1.status).toBe("applied");
    expect(conv(s).writes.w2.status).toBe("pending");
  });
});

describe("final review fixes", () => {
  const summary = (id: string, turn: number, status: WriteSummary["status"]): WriteSummary =>
    ({ writeId: id, turn, table: "t", kind: "update", rowCount: 1, rows, status });
  const startOn = (s: AppState, id: string, src: DataSource) => reducer(s, {
    type: "CONVERSATION_STARTED", id, source: src, database: "db", databases: ["db"], title: "q", createdAt: 2, mode: "agent",
  });
  const byId = (s: AppState, id: string) => s.conversations.find((c) => c.id === id)!;

  it("REVERT_SETTLED marks the reverted writes in every conversation on the same source", () => {
    let s = start();
    s = startOn(s, "t2", source);
    s = startOn(s, "t3", { id: "other", source_type: "test_write" } as DataSource);
    s = reducer(s, { type: "WRITES_SYNCED", id: "t1", writes: [summary("w1", 1, "applied")] });
    s = reducer(s, { type: "WRITES_SYNCED", id: "t2", writes: [summary("w2", 0, "applied")] });
    s = reducer(s, { type: "WRITES_SYNCED", id: "t3", writes: [summary("w2", 0, "applied")] });
    s = reducer(s, { type: "REVERT_SETTLED", id: "t1", sourceId: "src1", writeIds: ["w2", "w1"], reverted: true });
    expect(byId(s, "t1").writes.w1.status).toBe("reverted");
    expect(byId(s, "t2").writes.w2.status).toBe("reverted"); // cascaded from another thread
    expect(revertStateForTurn(byId(s, "t2"), 0).status).toBe("reverted");
    expect(byId(s, "t3").writes.w2.status).toBe("applied"); // same id, different source
  });

  it("SOURCE_RESET marks the writes reset in every conversation on that source", () => {
    let s = start();
    s = startOn(s, "t2", source);
    s = startOn(s, "t3", { id: "other", source_type: "test_write" } as DataSource);
    s = reducer(s, { type: "WRITES_SYNCED", id: "t1", writes: [summary("w1", 1, "applied")] });
    s = reducer(s, { type: "WRITES_SYNCED", id: "t2", writes: [summary("w2", 0, "applied")] });
    s = reducer(s, { type: "WRITES_SYNCED", id: "t3", writes: [summary("w2", 0, "applied")] });
    s = reducer(s, { type: "SOURCE_RESET", sourceId: "src1", writeIds: ["w1", "w2"] });
    expect(byId(s, "t1").writes.w1.status).toBe("reset");
    expect(byId(s, "t2").writes.w2.status).toBe("reset");
    expect(revertStateForTurn(byId(s, "t2"), 0).status).toBe("reset");
    expect(byId(s, "t3").writes.w2.status).toBe("applied");
  });

  it("REVERT_SETTLED keeps a settled outcome so the card collapses into a restore line", () => {
    let s = reducer(start(), { type: "WRITES_SYNCED", id: "t1", writes: [summary("w1", 1, "applied")] });
    s = reducer(s, { type: "REVERT_PLANNED", id: "t1", plan: buttonPlan() });
    const outcome = { revertId: "r1", turn: 1, writeIds: ["w1"], restoredRows: 3, startedByButton: true };
    s = reducer(s, { type: "REVERT_SETTLED", id: "t1", sourceId: "src1", writeIds: ["w1"], reverted: true, outcome });
    expect(conv(s).pendingRevert).toBeNull();
    expect(conv(s).revertOutcomes).toEqual([outcome]);
    // Settling the same revert again (e.g. a duplicate response) does not add a second line.
    s = reducer(s, { type: "REVERT_SETTLED", id: "t1", sourceId: "src1", writeIds: ["w1"], reverted: true, outcome });
    expect(conv(s).revertOutcomes).toHaveLength(1);
    const cancelled = reducer(start(), { type: "REVERT_SETTLED", id: "t1", sourceId: "src1", writeIds: [], reverted: false });
    expect(conv(cancelled).revertOutcomes ?? []).toEqual([]);
  });

  it("write events carry the primary key columns", () => {
    let s = send(start(), { ...request("w1"), pk: ["customer_id"] });
    expect(conv(s).writes.w1.pk).toEqual(["customer_id"]);
    s = send(s, applied("w1"));
    expect(conv(s).writes.w1.pk).toEqual(["customer_id"]);
    s = send(s, {
      type: "revert_confirmation_request", revert_id: "r1", status: "ok", target_ids: ["w1"],
      writes: [{ write_id: "w1", task_id: "t1", thread_label: "", table: "t", kind: "update", pk: ["customer_id"], rows }],
    });
    expect(conv(s).pendingRevert?.writes[0].pk).toEqual(["customer_id"]);
  });

  it("a write discarded for a conflict keeps the reason", () => {
    const s = send(send(start(), request("w1")), { type: "write_discarded", write_id: "w1", reason: "conflict" });
    expect(conv(s).writes.w1).toMatchObject({ status: "discarded", reason: "conflict" });
    const answered = reducer(send(start(), request("w2")), {
      type: "WRITE_ANSWERED", id: "t1", writeId: "w2", status: "discarded", reason: "conflict",
    });
    expect(conv(answered).writes.w2).toMatchObject({ status: "discarded", reason: "conflict" });
  });

  describe("write_rejected", () => {
    const rejected = (turn: number, category: string, rows: number | null = null, limit: number | null = null) =>
      ({ type: "write_rejected", turn, category, rows, limit });

    it("stores the latest rejection per turn and keeps the event in rawEvents", () => {
      let s = send(start(), rejected(0, "unsupported"));
      s = send(s, rejected(0, "too_many_rows", 12, 10));
      s = send(s, rejected(1, "no_rows"));
      expect(conv(s).writeRejections).toEqual({
        0: { category: "too_many_rows", rows: 12, limit: 10 },
        1: { category: "no_rows", rows: null, limit: null },
      });
      expect(conv(s).rawEvents.map((e) => e.type)).toEqual(["write_rejected", "write_rejected", "write_rejected"]);
    });

    it("applies after done without reopening the conversation", () => {
      let s = send(start(), { type: "done" });
      s = send(s, rejected(0, "read_only"));
      expect(conv(s).status).toBe("done");
      expect(conv(s).turnInFlight).toBe(false);
      expect(conv(s).writeRejections?.[0]?.category).toBe("read_only");
    });

    it("folds rejections from snapshots", () => {
      const events = [rejected(0, "no_rows")];
      let s = reducer(start(), { type: "SYNC_SESSION_STATE", id: "t1", state: { agent_events: events } });
      expect(conv(s).writeRejections?.[0]?.category).toBe("no_rows");
      s = reducer(start(), { type: "SYNC_AGENT_EVENTS", id: "t1", events: events as never[] });
      expect(conv(s).writeRejections?.[0]?.category).toBe("no_rows");
    });

    it("starts empty", () => {
      expect(conv(start()).writeRejections).toEqual({});
    });
  });
});
