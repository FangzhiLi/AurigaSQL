import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { bff, type DataSource } from "../api/bff";
import { reducer } from "./reducer";
import { initialState } from "./types";
import { useChat } from "./useChat";
import { TOO_SLOW, connectionError } from "../api/requestErrors";

vi.mock("react", () => ({
  useRef: (current: unknown) => ({ current }),
  useCallback: (callback: unknown) => callback,
}));
vi.mock("../api/bff", () => ({
  bff: {
    cancel: vi.fn(),
    cleanup: vi.fn(),
    session: vi.fn(),
    turn: vi.fn(),
    startFreechat: vi.fn(),
    summaryTitle: vi.fn(),
  },
}));
vi.mock("../api/client", () => ({ BFF_BASE: "http://127.0.0.1:6003" }));

class FakeSocket {
  readyState = 0;
  sent: Array<Record<string, unknown>> = [];
  onopen?: () => void;
  onclose?: () => void;
  onmessage?: (event: { data: string }) => void;

  constructor() {
    sockets.push(this);
  }

  open() {
    this.readyState = 1;
    this.onopen?.();
  }

  send(data: string) {
    this.sent.push(JSON.parse(data));
  }

  close() {
    this.readyState = 3;
    this.onclose?.();
  }

  receive(message: object) {
    this.onmessage?.({ data: JSON.stringify(message) });
  }
}

let sockets: FakeSocket[];
let dispose: () => void;

function startChats(...ids: string[]) {
  let state = initialState;
  const chat = useChat((action) => { state = reducer(state, action); });
  for (const id of ids) {
    state = reducer(state, {
      type: "CONVERSATION_STARTED", id, database: "db", databases: ["db"],
      title: id, createdAt: 1, mode: "agent",
    });
    chat.subscribe(id);
  }
  sockets[0].open();
  dispose = () => chat.clearConversations(ids);
  return {
    chat,
    conversation: (id: string) => state.conversations.find((conversation) => conversation.id === id),
  };
}

function reconnect() {
  sockets.at(-1)!.close();
  vi.advanceTimersByTime(500);
  const socket = sockets.at(-1)!;
  socket.open();
  return socket;
}

beforeEach(() => {
  sockets = [];
  dispose = () => {};
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.mocked(bff.session).mockImplementation(() => new Promise(() => {}));
  vi.mocked(bff.turn).mockImplementation(() => new Promise(() => {}));
  vi.mocked(bff.cancel).mockImplementation(() => Promise.resolve({ status: "ok" }));
  vi.mocked(bff.cleanup).mockImplementation(() => Promise.resolve({ status: "ok" }));
  vi.mocked(bff.summaryTitle).mockResolvedValue({ title: "" });
});

afterEach(() => {
  dispose();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

const source: DataSource = {
  id: "credit", source_group: "demo", engine: "sqlite", display_name: "Credit",
  ready: true, source_type: "demo", database: "credit", db_path: null,
  schema_path: null, connection_id: null, description: "", reason: "",
};

describe("chat startup", () => {
  function pendingStart() {
    let finish!: (started: Awaited<ReturnType<typeof bff.startFreechat>>) => void;
    vi.mocked(bff.startFreechat).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    return () => finish({
      task_id: "new", mode: "free-chat", source, database: "credit",
      databases: ["credit"], user_query: "Compare credit",
    });
  }

  it.each(["new", "optimistic"])("preserves focus after switching views while task %s starts", async (provisionalId) => {
    let state = reducer(initialState, {
      type: "CHAT_SUBMITTED", id: provisionalId, title: "Compare credit", createdAt: 2,
    });
    const chat = useChat((action) => { state = reducer(state, action); });
    const finish = pendingStart();
    const startup = chat.startConversation(
      source, "Compare credit", "agent", null, null, undefined, undefined, { taskId: provisionalId },
    );
    state = reducer(state, { type: "SET_VIEW", view: "canvas" });
    expect(state).toMatchObject({ view: "canvas", activeId: provisionalId });
    expect(bff.turn).not.toHaveBeenCalled();

    finish();
    await startup;
    dispose = () => chat.clearConversations(["new"]);

    expect(state).toMatchObject({ view: "canvas", activeId: "new", currentCanvasWorkId: "new" });
    expect(state.conversations).toHaveLength(1);
    expect(state.conversations[0]).toMatchObject({ id: "new", createdAt: 2 });
    expect(bff.turn).toHaveBeenCalledWith("new", "Compare credit", "a-interact", null);
    expect(bff.cleanup).not.toHaveBeenCalled();
    expect(bff.startFreechat).toHaveBeenCalledWith(source.id, "Compare credit", null, null, undefined, undefined, provisionalId);
  });

  it("asks for the sidebar title with the chat's model", async () => {
    const chat = useChat(() => {});
    const finish = pendingStart();
    const startup = chat.startConversation(source, "Compare credit", "agent", "gemini-profile");
    finish();
    await startup;
    dispose = () => chat.clearConversations(["new"]);

    expect(bff.summaryTitle).toHaveBeenCalledWith("Compare credit", "gemini-profile");
  });

  it("cleans up a created session when the user explicitly cancels startup", async () => {
    const dispatch = vi.fn();
    const chat = useChat(dispatch);
    const finish = pendingStart();
    const controller = new AbortController();
    const startup = chat.startConversation(source, "Compare credit", "agent", null, null, undefined, controller.signal);
    controller.abort();
    finish();
    await startup;

    expect(bff.cleanup).toHaveBeenCalledExactlyOnceWith("new");
    expect(dispatch).not.toHaveBeenCalled();
    expect(bff.turn).not.toHaveBeenCalled();
    expect(sockets).toHaveLength(0);
  });

  it("starts a temporary session without generating a title and continues it on follow-up", async () => {
    let state = initialState;
    const chat = useChat((action) => { state = reducer(state, action); });
    const finish = pendingStart();
    const startup = chat.startConversation(
      source, "Compare credit", "agent", null, null, undefined, undefined, { temporary: true },
    );
    finish();
    await startup;
    dispose = () => chat.clearConversations(["new"]);

    expect(state).toMatchObject({ view: "result", activeId: "new" });
    expect(state.conversations[0]).toMatchObject({ id: "new", temporary: true });
    expect(bff.startFreechat).toHaveBeenCalledWith(source.id, "Compare credit", null, null, undefined, true);
    expect(bff.summaryTitle).not.toHaveBeenCalled();
    chat.sendMessage("new", "Compare with last month");
    expect(bff.turn).toHaveBeenLastCalledWith("new", "Compare with last month", "a-interact", undefined);
  });

  it("discards a temporary session even when navigation interrupts its creation", async () => {
    const dispatch = vi.fn();
    const chat = useChat(dispatch);
    const finish = pendingStart();
    const controller = new AbortController();
    const startup = chat.startConversation(
      source, "Compare credit", "agent", null, null, undefined, controller.signal, { temporary: true },
    );
    controller.abort();
    finish();
    await startup;

    expect(bff.cleanup).toHaveBeenCalledExactlyOnceWith("new");
    expect(dispatch).not.toHaveBeenCalled();
    expect(bff.turn).not.toHaveBeenCalled();
    expect(bff.summaryTitle).not.toHaveBeenCalled();
  });

  it("uses the latest view selected while a temporary question is starting", async () => {
    let state = initialState;
    const chat = useChat((action) => { state = reducer(state, action); });
    const finish = pendingStart();
    const getMode = vi.fn<() => "agent" | "workspace">().mockReturnValue("agent");
    const startup = chat.startConversation(
      source, "Compare credit", "agent", null, null, undefined, undefined,
      { temporary: true, canvasWorkId: "temporary-work", getMode },
    );
    getMode.mockReturnValue("workspace");
    finish();
    await startup;
    dispose = () => chat.clearConversations(["new"]);

    expect(state).toMatchObject({ view: "canvas", activeId: "new" });
    expect(state.conversations[0]).toMatchObject({ temporary: true, canvasWorkId: "temporary-work" });
    expect(bff.startFreechat).toHaveBeenCalledTimes(1);
    expect(bff.turn).toHaveBeenCalledExactlyOnceWith("new", "Compare credit", "a-interact", null);
  });

  it("avoids creating a session when startup was already canceled", async () => {
    const chat = useChat(vi.fn());
    const controller = new AbortController();
    controller.abort();
    await expect(chat.startConversation(
      source, "Compare credit", "agent", null, null, undefined, controller.signal,
    )).rejects.toMatchObject({ name: "AbortError" });
    expect(bff.startFreechat).not.toHaveBeenCalled();
  });
});

describe("chat event subscriptions", () => {
  it("keeps completed history when the backend restarts and reconnects only active tasks", () => {
    const { conversation } = startChats("completed", "running");
    sockets[0].receive({ task_id: "running", index: 0, event: { type: "user_message", text: "Work in progress" } });
    const answer = { type: "final_answer", text: "The answer", sql: null, result: null };
    sockets[0].receive({ task_id: "completed", index: 0, event: answer });
    expect(conversation("completed")?.status).toBe("done");
    expect(sockets[0].sent.at(-1)).not.toMatchObject({ op: "unsubscribe", task_id: "completed" });
    sockets[0].receive({ task_id: "completed", index: 1, event: { type: "done" } });
    expect(sockets[0].sent.at(-1)).toEqual({ op: "unsubscribe", task_id: "completed" });

    const socket = reconnect();
    expect(socket.sent).toEqual([{ op: "subscribe", task_id: "running", after: 0 }]);
    socket.receive({ task_id: "running", type: "not_found" });

    expect(conversation("completed")).toMatchObject({
      status: "done", error: null, sseConnected: false, rawEvents: [answer, { type: "done" }],
    });
    expect(conversation("running")).toMatchObject({
      status: "error", error: expect.stringContaining("session is no longer available"), sseConnected: false,
    });
  });

  it.each(["done", "stopped"] as const)("preserves %s when not_found arrives before stream cleanup", (status) => {
    const { chat, conversation } = startChats("task");
    if (status === "done") {
      sockets[0].receive({ task_id: "task", index: 0, event: { type: "final_answer", text: "saved" } });
    } else {
      chat.cancel("task");
    }
    expect(conversation("task")?.status).toBe(status);

    reconnect().receive({ task_id: "task", type: "not_found" });

    expect(conversation("task")).toMatchObject({ status, error: null, sseConnected: false });
  });

  it("keeps the agent's error when its turn ends", () => {
    const { conversation } = startChats("task");
    sockets[0].receive({ task_id: "task", index: 0, event: { type: "error", message: "Query failed" } });
    sockets[0].receive({ task_id: "task", index: 1, event: { type: "done" } });

    expect(conversation("task")).toMatchObject({ status: "error", error: "Query failed", sseConnected: false });
  });

  it("uses the final HTTP snapshot if the socket drops before the done event", async () => {
    const { chat, conversation } = startChats("task");
    const events = [{ type: "final_answer", text: "The answer" }, { type: "done" }];
    vi.mocked(bff.turn).mockResolvedValueOnce({
      task_id: "task", session_id: "task", mode: "dbagent", response: "The answer", adk_available: true,
      state: { task_done: true, agent_events: events },
    });
    chat.sendMessage("task", "Query");
    sockets[0].close();
    await vi.advanceTimersByTimeAsync(500);

    expect(sockets).toHaveLength(1);
    expect(conversation("task")).toMatchObject({ status: "done", rawEvents: events });
  });

  describe("when the turn request fails before the backend answers it", () => {
    // A proxy such as Cloudflare gives up on a request after 100s and answers 524 itself, while
    // the backend keeps running the turn, for instance waiting for the user to confirm a write.
    const proxyTimeout = () => connectionError(TOO_SLOW, 524);
    const snapshot = (state: Record<string, unknown>) => ({ task_id: "task", state }) as Awaited<ReturnType<typeof bff.session>>;

    it("keeps following the turn the backend is still running", async () => {
      const { chat, conversation } = startChats("task");
      const asked = { type: "user_message", text: "Fix the city names" };
      vi.mocked(bff.turn).mockRejectedValueOnce(proxyTimeout());
      vi.mocked(bff.session).mockResolvedValueOnce(snapshot({ execution_status: "waiting_user", agent_events: [asked] }));

      chat.sendMessage("task", "Fix the city names");
      sockets[0].receive({ task_id: "task", index: 0, event: asked });
      await vi.advanceTimersByTimeAsync(0);

      expect(conversation("task")).toMatchObject({ status: "active", error: null, turnInFlight: true, sseConnected: true });
      sockets[0].receive({ task_id: "task", index: 1, event: { type: "final_answer", text: "Fixed 3 rows" } });
      sockets[0].receive({ task_id: "task", index: 2, event: { type: "done" } });
      expect(conversation("task")).toMatchObject({ status: "done", error: null, turnInFlight: false });
    });

    it("shows the turn the backend finished meanwhile", async () => {
      const { chat, conversation } = startChats("task");
      const events = [{ type: "user_message", text: "Query" }, { type: "final_answer", text: "The answer" }, { type: "done" }];
      vi.mocked(bff.turn).mockRejectedValueOnce(proxyTimeout());
      vi.mocked(bff.session).mockResolvedValueOnce(snapshot({ execution_status: "done", task_done: true, agent_events: events }));

      chat.sendMessage("task", "Query");
      await vi.advanceTimersByTimeAsync(0);

      expect(conversation("task")).toMatchObject({ status: "done", error: null, rawEvents: events, sseConnected: false });
    });

    it("explains the failure in plain words when the backend never started the turn", async () => {
      const { chat, conversation } = startChats("task");
      vi.mocked(bff.turn).mockRejectedValueOnce(proxyTimeout());
      vi.mocked(bff.session).mockResolvedValueOnce(snapshot({ execution_status: "idle", agent_events: [] }));

      chat.sendMessage("task", "Query");
      await vi.advanceTimersByTimeAsync(0);

      expect(conversation("task")).toMatchObject({ status: "error", error: `${TOO_SLOW} (Error 524)`, turnInFlight: false });
    });

    it("explains the failure when the backend can't be asked either", async () => {
      const { chat, conversation } = startChats("task");
      vi.mocked(bff.turn).mockRejectedValueOnce(proxyTimeout());
      vi.mocked(bff.session).mockRejectedValueOnce(proxyTimeout());

      chat.sendMessage("task", "Query");
      await vi.advanceTimersByTimeAsync(0);

      expect(conversation("task")).toMatchObject({ status: "error", error: `${TOO_SLOW} (Error 524)` });
    });

    it("shows the backend's own error as it is", async () => {
      const { chat, conversation } = startChats("task");
      vi.mocked(bff.session).mockClear();
      vi.mocked(bff.turn).mockRejectedValueOnce(Object.assign(new Error("A turn is already running"), { status: 409 }));

      chat.sendMessage("task", "Query");
      await vi.advanceTimersByTimeAsync(0);

      expect(bff.session).not.toHaveBeenCalled();
      expect(conversation("task")).toMatchObject({ status: "error", error: "A turn is already running" });
    });
  });

  it("unsubscribes on the cancellation event and resumes after it for a follow-up", () => {
    const { chat, conversation } = startChats("task");
    chat.cancel("task");
    sockets[0].receive({ task_id: "task", index: 0, event: { type: "done" } });
    expect(conversation("task")?.status).toBe("stopped");
    expect(sockets[0].sent.at(-1)).toEqual({ op: "unsubscribe", task_id: "task" });

    chat.sendMessage("task", "Follow-up");
    sockets[1].open();
    expect(sockets[1].sent).toEqual([{ op: "subscribe", task_id: "task", after: 0 }]);
    sockets[0].receive({ task_id: "task", type: "not_found" });
    sockets[1].receive({ task_id: "task", index: 0, event: { type: "done" } });
    const message = { type: "user_message", text: "Follow-up" };
    sockets[1].receive({ task_id: "task", index: 1, event: message });
    expect(conversation("task")).toMatchObject({ status: "active", rawEvents: [{ type: "done" }, message] });
  });
});
