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
    const { isConnectionError } = await import("./requestErrors");
    expect(isConnectionError(error)).toBe(false);
  });

  it.each([
    [524, "AurigaSQL took too long to respond. Please try again in a moment."],
    [504, "AurigaSQL took too long to respond. Please try again in a moment."],
    [502, "Can't reach AurigaSQL right now. Check your internet connection and try again."],
    [522, "Can't reach AurigaSQL right now. Check your internet connection and try again."],
    [500, "AurigaSQL ran into a problem. Please try again."],
  ])("turns a %i error page into a plain sentence with a small code", async (status, sentence) => {
    // Cloudflare answers a slow backend with its own HTML page, over HTTP/2 with no status text.
    stubBackend(new Response('<!DOCTYPE html>\n<!--[if lt IE 7]> <html class="no-js ie6 oldie" lang="en-US">', { status }));
    const { jsonFetch } = await import("./client");
    const { isConnectionError } = await import("./requestErrors");

    const error = await jsonFetch("/turn", { json: {} }).catch((e: unknown) => e);

    expect((error as Error).message).toBe(`${sentence} (Error ${status})`);
    expect((error as { status?: number }).status).toBe(status);
    expect(isConnectionError(error)).toBe(true);
  });

  it("keeps a backend error without a readable detail out of the connection failures", async () => {
    stubBackend(new Response(JSON.stringify({ detail: [{ msg: "field required" }] }), { status: 422 }));
    const { jsonFetch } = await import("./client");
    const { isConnectionError } = await import("./requestErrors");

    const error = await jsonFetch("/turn", { json: {} }).catch((e: unknown) => e);

    expect((error as Error).message).toBe("AurigaSQL ran into a problem. Please try again. (Error 422)");
    expect(isConnectionError(error)).toBe(false);
  });

  it("says the server can't be reached when the request never gets a response", async () => {
    stubBackend(new Response(""));
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    const { jsonFetch } = await import("./client");
    const { isConnectionError } = await import("./requestErrors");

    const error = await jsonFetch("/turn", { json: {} }).catch((e: unknown) => e);

    expect((error as Error).message).toBe("Can't reach AurigaSQL right now. Check your internet connection and try again.");
    expect(isConnectionError(error)).toBe(true);
  });

  it("says the server took too long when the request times out", async () => {
    stubBackend(new Response(""));
    vi.stubGlobal("fetch", vi.fn((_url: string, init: RequestInit) => new Promise((_resolve, reject) => {
      init.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
    })));
    const { jsonFetch } = await import("./client");

    const error = await jsonFetch("/connections", { timeoutMs: 5 }).catch((e: unknown) => e);

    expect((error as Error).message).toBe("AurigaSQL took too long to respond. Please try again in a moment.");
  });
});
