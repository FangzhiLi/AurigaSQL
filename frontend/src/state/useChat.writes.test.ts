import { beforeEach, describe, expect, it, vi } from "vitest";
import { bff, type DataSource } from "../api/bff";
import { reducer } from "./reducer";
import { initialState, type AppState } from "./types";
import { useChat } from "./useChat";

vi.mock("react", () => ({
  useRef: (current: unknown) => ({ current }),
  useCallback: (callback: unknown) => callback,
}));
vi.mock("../api/bff", () => ({
  bff: { confirmWrite: vi.fn(), revert: vi.fn(), confirmRevert: vi.fn(), listWrites: vi.fn() },
}));
vi.mock("../api/client", () => ({ BFF_BASE: "http://127.0.0.1:6003" }));

const rows = [{ before: { id: 1 }, after: { id: 2 } }];
const source = (source_type: string) => ({ id: "src1", source_type }) as DataSource;
let state: AppState;
const conv = () => state.conversations[0];

function setup(sourceType = "test_write") {
  state = reducer(initialState, {
    type: "CONVERSATION_STARTED", id: "t1", source: source(sourceType), database: "db", databases: ["db"], title: "q", createdAt: 1, mode: "agent",
  });
  return useChat((action) => { state = reducer(state, action); }, (id) => state.conversations.find((c) => c.id === id));
}
const pendingWrite = () => {
  state = reducer(state, { type: "SSE_EVENT", id: "t1", eventIndex: 0, event: {
    type: "write_confirmation_request", write_id: "w1", turn: 1, table: "t", kind: "update", row_count: 1, rows,
  } as never });
};
const httpError = (status: number) => Object.assign(new Error(String(status)), { status });

beforeEach(() => vi.resetAllMocks());

describe("useChat writes", () => {
  it("applies optimistically", async () => {
    const chat = setup();
    pendingWrite();
    let release!: () => void;
    vi.mocked(bff.confirmWrite).mockReturnValue(new Promise((r) => { release = () => r({ status: "applied", write_id: "w1" }); }));
    const done = chat.answerWrite("t1", "w1", "apply");
    expect(conv().writes.w1.status).toBe("applied");
    release();
    await done;
    expect(bff.confirmWrite).toHaveBeenCalledWith("t1", "w1", "apply");
  });

  it("treats 404 as no longer waiting", async () => {
    const chat = setup();
    pendingWrite();
    vi.mocked(bff.confirmWrite).mockRejectedValue(httpError(404));
    await chat.answerWrite("t1", "w1", "apply");
    expect(conv().writes.w1.status).toBe("discarded");
  });

  it("keeps the optimistic state on 409", async () => {
    const chat = setup();
    pendingWrite();
    vi.mocked(bff.confirmWrite).mockRejectedValue(httpError(409));
    await chat.answerWrite("t1", "w1", "apply");
    expect(conv().writes.w1.status).toBe("applied");
  });

  it("restores pending and rethrows other failures", async () => {
    const chat = setup();
    pendingWrite();
    vi.mocked(bff.confirmWrite).mockRejectedValue(httpError(500));
    await expect(chat.answerWrite("t1", "w1", "discard")).rejects.toThrow();
    expect(conv().writes.w1.status).toBe("pending");
  });

  it("revertTurn plans the turn's applied writes with startedByButton and no rawEvents", async () => {
    const chat = setup();
    state = reducer(state, { type: "WRITES_SYNCED", id: "t1", writes: [
      { writeId: "w1", turn: 1, table: "t", kind: "update", rowCount: 1, rows, status: "applied" },
    ] });
    vi.mocked(bff.revert).mockResolvedValue({ revertId: "r1", sourceId: "src1", status: "ok", targetIds: [], writes: [], reason: "", startedByButton: false, answering: false, blockedRows: [], sql: [] });
    await chat.revertTurn("t1", 1);
    expect(bff.revert).toHaveBeenCalledWith("src1", ["w1"]);
    expect(conv().pendingRevert).toMatchObject({ revertId: "r1", sourceId: "src1", startedByButton: true, answering: false, blockedRows: [], sql: [] });
    expect(conv().rawEvents).toHaveLength(0);
  });

  it("answerRevert marks the reverted writes", async () => {
    const chat = setup();
    state = reducer(state, { type: "WRITES_SYNCED", id: "t1", writes: [
      { writeId: "w1", turn: 1, table: "t", kind: "update", rowCount: 1, rows, status: "applied" },
    ] });
    state = reducer(state, { type: "REVERT_PLANNED", id: "t1", plan: {
      revertId: "r1", sourceId: "src1", status: "ok", targetIds: [], writes: [], reason: "", startedByButton: true, answering: false, blockedRows: [], sql: [] } });
    vi.mocked(bff.confirmRevert).mockResolvedValue({ status: "reverted", writeIds: ["w1"] });
    await chat.answerRevert("t1", "r1", "revert");
    expect(bff.confirmRevert).toHaveBeenCalledWith("src1", "r1", "revert");
    expect(conv().writes.w1.status).toBe("reverted");
    expect(conv().pendingRevert).toBeNull();
  });

  it("syncWrites loads writes for writable sources only", async () => {
    vi.mocked(bff.listWrites).mockResolvedValue({ writes: [
      { writeId: "w1", turn: 1, table: "t", kind: "update", rowCount: 1, rows, status: "pending" },
    ] });
    await setup("demo").syncWrites("t1");
    expect(bff.listWrites).not.toHaveBeenCalled();
    await setup("test_write").syncWrites("t1");
    expect(bff.listWrites).toHaveBeenCalledWith("t1", "src1");
    expect(conv().writes.w1.status).toBe("pending");
  });

  const plan = (over = {}) => ({
    revertId: "r1", sourceId: "src1", status: "ok" as const, targetIds: [] as string[], writes: [], reason: "", startedByButton: true,
    answering: false, blockedRows: [], sql: [], ...over,
  });
  const appliedWrite = { writeId: "w1", turn: 1, table: "t", kind: "update" as const, rowCount: 1, rows, status: "applied" as const };

  it("answerRevert marks the plan answering before the request settles", async () => {
    const chat = setup();
    state = reducer(state, { type: "WRITES_SYNCED", id: "t1", writes: [appliedWrite] });
    state = reducer(state, { type: "REVERT_PLANNED", id: "t1", plan: plan() });
    let release!: () => void;
    vi.mocked(bff.confirmRevert).mockReturnValue(new Promise((r) => { release = () => r({ status: "reverted", writeIds: ["w1"] }); }));
    const done = chat.answerRevert("t1", "r1", "revert");
    expect(conv().pendingRevert?.answering).toBe(true);
    release();
    await done;
    expect(conv().pendingRevert).toBeNull();
  });

  it("a 409 'already running' keeps the plan answering", async () => {
    const chat = setup();
    state = reducer(state, { type: "REVERT_PLANNED", id: "t1", plan: plan() });
    vi.mocked(bff.confirmRevert).mockRejectedValue(Object.assign(new Error("Revert r1 is already running."), { status: 409 }));
    await chat.answerRevert("t1", "r1", "revert");
    expect(conv().pendingRevert).toMatchObject({ answering: true });
    expect(conv().pendingRevert?.error).toBeUndefined();
  });

  it("a 409 conflict keeps the plan with the server message", async () => {
    const chat = setup();
    state = reducer(state, { type: "REVERT_PLANNED", id: "t1", plan: plan() });
    vi.mocked(bff.confirmRevert).mockRejectedValue(Object.assign(new Error("Row 3 changed. Nothing was reverted."), { status: 409 }));
    await chat.answerRevert("t1", "r1", "revert");
    expect(conv().pendingRevert).toMatchObject({ answering: false, error: "Row 3 changed. Nothing was reverted." });
  });

  it("revertTurn does nothing while a live revert is pending", async () => {
    const chat = setup();
    state = reducer(state, { type: "WRITES_SYNCED", id: "t1", writes: [appliedWrite] });
    state = reducer(state, { type: "REVERT_PLANNED", id: "t1", plan: plan({ writes: [{ writeId: "w9", threadLabel: "", table: "t", kind: "update", rows }] }) });
    await chat.revertTurn("t1", 1);
    expect(bff.revert).not.toHaveBeenCalled();
  });

  it("revertTurn plans again over a blocked plan", async () => {
    const chat = setup();
    state = reducer(state, { type: "WRITES_SYNCED", id: "t1", writes: [appliedWrite] });
    state = reducer(state, { type: "REVERT_PLANNED", id: "t1", plan: plan({ status: "blocked" }) });
    vi.mocked(bff.revert).mockResolvedValue(plan({ revertId: "r2", startedByButton: false }));
    await chat.revertTurn("t1", 1);
    expect(conv().pendingRevert).toMatchObject({ revertId: "r2", startedByButton: true });
  });
});
