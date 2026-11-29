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
    });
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
});
