import { afterEach, describe, expect, it, vi } from "vitest";

describe("bff api contract", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("keeps the raw provider error next to the readable connection-test message", async () => {
    vi.stubGlobal("window", {
      aurigaDesktop: { backendBase: "http://bff.test" },
      setTimeout: globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ ok: false, message: "OpenAI rejected the API key.", detail: "AuthenticationError: Incorrect API key provided" }),
      { status: 200, statusText: "OK" },
    )));
    const { bff } = await import("./bff");

    await expect(bff.testLlmDraft({ provider: "openai", model: "openai/gpt-5.4", api_key: "sk-bad" })).resolves.toEqual({
      ok: false,
      message: "OpenAI rejected the API key.",
      detail: "AuthenticationError: Incorrect API key provided",
      timed_out: false,
    });
  });

  const stubBff = (body: unknown, delays?: number[]) => {
    vi.stubGlobal("window", {
      aurigaDesktop: { backendBase: "http://bff.test" },
      setTimeout: ((fn: () => void, ms?: number) => {
        delays?.push(ms ?? 0);
        return globalThis.setTimeout(fn, ms);
      }) as typeof globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
    const fetchMock = vi.fn(async (..._args: unknown[]) => new Response(JSON.stringify(body), { status: 200, statusText: "OK" }));
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  };

  it("parses the Ollama probe", async () => {
    stubBff({
      reachable: true,
      version: "0.9.0",
      models: [
        { name: "a", size_bytes: 5, tools: true, remote: false },
        { name: "b", size_bytes: 6, tools: false, remote: false },
        { name: "c", tools: null, remote: true, extra: 1 },
        { name: "d", size_bytes: 1, tools: "yes", remote: false },
      ],
      message: "ok",
      detail: "",
    });
    const { bff } = await import("./bff");
    const res = await bff.ollamaModels({ api_base: "http://localhost:11434" });
    expect(res.reachable).toBe(true);
    expect(res.version).toBe("0.9.0");
    expect(res.models.map((m) => m.tools)).toEqual([true, false, null, null]);
    expect(res.models.map((m) => m.size_bytes)).toEqual([5, 6, 0, 1]);
    expect(res.models[2].remote).toBe(true);
  });

  it("ollamaModels sends POST without the key in the URL", async () => {
    const delays: number[] = [];
    const fetchMock = stubBff({ reachable: false, version: "", models: [], message: "", detail: "" }, delays);
    const { bff } = await import("./bff");
    await bff.ollamaModels({ api_base: "https://ollama.com", api_key: "secret-key-123" });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://bff.test/llm/ollama/models");
    expect(url).not.toContain("secret-key-123");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({ api_base: "https://ollama.com", api_key: "secret-key-123" });
    expect(delays).toContain(10000);
  });

  it("connection test reports timed_out", async () => {
    stubBff({ ok: false, message: "slow", detail: "d", timed_out: true });
    const { bff } = await import("./bff");
    await expect(bff.testLlmDraft({ provider: "ollama" })).resolves.toMatchObject({ timed_out: true });
    await expect(bff.testLlmConfig("p1")).resolves.toMatchObject({ timed_out: true });
  });

  it("testLlmDraft uses a passed timeoutMs", async () => {
    const delays: number[] = [];
    stubBff({ ok: true, message: "", detail: "" }, delays);
    const { bff } = await import("./bff");
    await bff.testLlmDraft({ provider: "ollama" }, { timeoutMs: 140000 });
    expect(delays).toContain(140000);
    expect(delays).not.toContain(30000);
  });

  it("create returns created_id", async () => {
    stubBff({ default_model_id: "m", profiles: [], created_id: "p9" });
    const { bff } = await import("./bff");
    const payload = { label: "L", provider: "ollama" as const, model: "m", api_key: "", api_base: "", enabled: true };
    await expect(bff.createLlmConfig(payload)).resolves.toMatchObject({ created_id: "p9" });
    stubBff({ default_model_id: "m", profiles: [] });
    await expect(bff.createLlmConfig(payload)).resolves.toMatchObject({ created_id: "" });
  });

  it("parses freechat start responses without a legacy budget field", async () => {
    vi.stubGlobal("window", {
      aurigaDesktop: { backendBase: "http://bff.test" },
      setTimeout: globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
    const fetchMock = vi.fn(async () => {
      return new Response(
        JSON.stringify({
          task_id: "freechat_123",
          mode: "free-chat",
          user_query: "How many rows?",
          source: {
            id: "demo_sqlite",
            source_group: "bird",
            engine: "sqlite",
            display_name: "Demo SQLite",
            ready: true,
            source_type: "demo",
            database: "demo",
            db_path: "/tmp/demo.sqlite",
            schema_path: null,
            connection_id: null,
            description: "",
            reason: "",
          },
        }),
        { status: 200, statusText: "OK" },
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const { bff } = await import("./bff");

    const started = await bff.startFreechat("demo_sqlite", "How many rows?");

    expect(started.task_id).toBe("freechat_123");
    expect(started.database).toBe("Demo SQLite");
    expect(started).not.toHaveProperty("budget");
    expect(fetchMock).toHaveBeenCalledWith(
      "http://bff.test/freechat/start",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          source_id: "demo_sqlite",
          query: "How many rows?",
        }),
      }),
    );
  });

  it("parses product-facing demo connection groups", async () => {
    vi.stubGlobal("window", {
      aurigaDesktop: { backendBase: "http://bff.test" },
      setTimeout: globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
      connections: [{
        source_group: "bird",
        label: "BIRD SQLite",
        engine: "sqlite",
        description: "Bundled demo data",
        connected: true,
        ready_count: 6,
        reason: "",
      }],
    }), { status: 200, statusText: "OK" })));

    const { bff } = await import("./bff");
    const response = await bff.demoConnections();

    expect(response.connections).toHaveLength(1);
    expect(response.connections[0].source_group).toBe("bird");
  });

  it.each([
    [{}, false],
    [{ features: { temporary_chat: false } }, false],
    [{ features: { temporary_chat: true } }, true],
  ])("requires an explicit Temporary Chat capability", async (body, enabled) => {
    vi.stubGlobal("window", {
      aurigaDesktop: { backendBase: "http://bff.test" },
      setTimeout: globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body))));
    const { bff } = await import("./bff");
    await expect(bff.temporaryChatEnabled()).resolves.toBe(enabled);
  });

  it("resolveDataSource uses the long timeout and parses the response", async () => {
    const delays: number[] = [];
    vi.stubGlobal("window", {
      aurigaDesktop: { backendBase: "http://bff.test" },
      setTimeout: ((fn: () => void, ms?: number) => {
        delays.push(ms ?? 0);
        return globalThis.setTimeout(fn, ms);
      }) as typeof globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      source: {
        id: "demo_sqlite",
        source_group: "bird",
        engine: "sqlite",
        display_name: "Demo SQLite",
        ready: true,
        source_type: "demo",
        database: "demo",
        db_path: "/tmp/demo.sqlite",
        schema_path: null,
        connection_id: null,
        description: "",
      },
      reason: "matches",
    }), { status: 200, statusText: "OK" }));
    vi.stubGlobal("fetch", fetchMock);
    const { bff, RESOLVE_REQUEST_TIMEOUT_MS } = await import("./bff");

    expect(RESOLVE_REQUEST_TIMEOUT_MS).toBe(130000);
    const resolved = await bff.resolveDataSource("q");

    expect(resolved.source.id).toBe("demo_sqlite");
    expect(resolved.reason).toBe("matches");
    expect(fetchMock).toHaveBeenCalledWith("http://bff.test/data-sources/resolve", expect.objectContaining({ method: "POST" }));
    expect(delays).toContain(130000);
  });

  it.each([
    ["ollama_chat/qwen3:1.7b", "Qwen3 1.7B (Ollama)"],
    ["openai/Qwen3-1.7B-Q4_K_M", "Local Model · Qwen3 1.7B"],
  ])("labels %s as %s", async (model, expected) => {
    vi.stubGlobal("window", {
      aurigaDesktop: { backendBase: "http://bff.test" },
      setTimeout: globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
      default: "m1",
      models: [{ id: "m1", label: "Qwen3 1.7B (Ollama)", model, provider: "ollama", available: true }],
    }))));
    const { bff } = await import("./bff");
    const { models } = await bff.models();
    expect(models[0].label).toBe(expected);
  });

  it("parses a blocked revert plan with its blocked rows and SQL", async () => {
    vi.stubGlobal("window", {
      aurigaDesktop: { backendBase: "http://bff.test" },
      setTimeout: globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
      revert_id: "r1", source_id: "src1", status: "blocked", target_ids: ["w1"], reason: "changed outside",
      writes: [{ write_id: "w1", thread_label: "Chat", table: "t", kind: "update", rows: [{ before: { id: 1 }, after: { id: 2 } }] }],
      blocked_rows: [{ table: "t", key: { id: 1 }, expected: { id: 2 }, current: { id: 9 }, found_by_write: null }],
      sql: ["UPDATE t SET id = 1"],
    }), { status: 200, statusText: "OK" })));
    const { bff } = await import("./bff");
    await expect(bff.revert("src1", ["w1"])).resolves.toMatchObject({
      revertId: "r1", sourceId: "src1", status: "blocked", targetIds: ["w1"], reason: "changed outside", answering: false, startedByButton: false,
      blockedRows: [{ table: "t", key: { id: 1 }, expected: { id: 2 }, current: { id: 9 }, foundByWrite: null }],
      sql: ["UPDATE t SET id = 1"],
    });
  });
  const stubJson = (body: unknown) => {
    vi.stubGlobal("window", {
      aurigaDesktop: { backendBase: "http://bff.test" },
      setTimeout: globalThis.setTimeout,
      clearTimeout: globalThis.clearTimeout,
    });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status: 200, statusText: "OK" })));
  };

  it("carries the primary key columns of writes and revert plan writes", async () => {
    const rows = [{ before: { name: "Ann", customer_id: 7 }, after: { name: "Bo", customer_id: 7 } }];
    stubJson({ writes: [{
      write_id: "w1", turn: 0, table: "customers", kind: "update", pk: ["customer_id"], row_count: 1, rows, status: "applied",
    }] });
    let { bff } = await import("./bff");
    expect((await bff.listWrites("t1", "src1")).writes[0].pk).toEqual(["customer_id"]);
    vi.resetModules();
    stubJson({
      revert_id: "r1", source_id: "src1", status: "ok", target_ids: ["w1"], reason: "", sql: [], blocked_rows: [],
      writes: [{ write_id: "w1", thread_label: "", table: "customers", kind: "update", pk: ["customer_id"], rows }],
    });
    ({ bff } = await import("./bff"));
    expect((await bff.revert("src1", ["w1"])).writes[0].pk).toEqual(["customer_id"]);
  });

  it("counts the rows a confirmed revert restored", async () => {
    stubJson({ status: "reverted", revert_id: "r1", writes: [
      { write_id: "w2", row_count: 2, rows: [] }, { write_id: "w1", row_count: 1, rows: [] },
    ] });
    const { bff } = await import("./bff");
    await expect(bff.confirmRevert("src1", "r1", "revert")).resolves.toEqual({
      status: "reverted", writeIds: ["w2", "w1"], restoredRows: 3,
    });
  });

  const sourceRow = { id: "bird:fin", source_group: "bird", engine: "sqlite", display_name: "Financial", ready: true };

  it("parses write_state on data sources and tolerates it missing or malformed", async () => {
    stubBff({ sources: [
      { ...sourceRow, write_state: { writable: true, changes: 2, demo_updated: false } },
      sourceRow,
      { ...sourceRow, write_state: { writable: "yes" } },
      { ...sourceRow, write_state: null },
    ] });
    const { bff } = await import("./bff");
    const { sources } = await bff.dataSources();
    expect(sources[0].write_state).toEqual({ writable: true, changes: 2, demo_updated: false });
    expect(sources.slice(1).map((x) => x.write_state)).toEqual([null, null, null]);
  });

  it("resetDataSource posts to the reset route", async () => {
    const fetchMock = stubBff({ source_id: "bird:fin", reset_write_ids: ["w1", "w2"] });
    const { bff } = await import("./bff");
    await expect(bff.resetDataSource("bird:fin")).resolves.toEqual({ source_id: "bird:fin", reset_write_ids: ["w1", "w2"] });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("http://bff.test/data-sources/bird%3Afin/reset");
    expect(init.method).toBe("POST");
  });

  it("accepts the reset write status", async () => {
    stubBff({ writes: [{ write_id: "w1", turn: 1, table: "t", kind: "update", row_count: 1, rows: [], status: "reset" }] });
    const { bff } = await import("./bff");
    const res = await bff.listWrites("t1", "bird:fin");
    expect(res.writes[0].status).toBe("reset");
  });
});
