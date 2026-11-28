import { afterEach, describe, expect, it, vi } from "vitest";

function stubBackend(response: Response) {
  vi.stubGlobal("window", {
    aurigaDesktop: { backendBase: "http://bff.test" },
    setTimeout: globalThis.setTimeout,
    clearTimeout: globalThis.clearTimeout,
  });
  vi.stubGlobal("fetch", vi.fn(async () => response));
}

describe("jsonFetch errors", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("uses the backend's detail message in full", async () => {
    // FastAPI answers HTTPException with {"detail": "..."}; database errors are long.
    const detail =
      'Could not connect to postgres database read-only: connection failed: connection to server at "127.0.0.1", ' +
      'port 55432 failed: FATAL: password authentication failed for user "auriga_ro"';
    stubBackend(new Response(JSON.stringify({ detail }), { status: 400, statusText: "Bad Request" }));
    const { jsonFetch } = await import("./client");

    const error = await jsonFetch("/connections", { json: {} }).catch((e: unknown) => e);

    expect(error).toBeInstanceOf(Error);
    expect((error as Error).message).toBe(detail);
    expect((error as { status?: number }).status).toBe(400);
  });

  it("keeps the status line when the body has no detail", async () => {
    stubBackend(new Response("upstream timed out", { status: 502, statusText: "Bad Gateway" }));
    const { jsonFetch } = await import("./client");

    const error = await jsonFetch("/connections").catch((e: unknown) => e);

    expect((error as Error).message).toBe("502 Bad Gateway: upstream timed out");
    expect((error as { status?: number }).status).toBe(502);
  });
});
