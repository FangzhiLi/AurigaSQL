import { describe, expect, it } from "vitest";
import type { DataSource } from "../api/bff";
import {
  chatSidebarSources,
  confirmAndDeleteConnection,
  deleteConnectionMessage,
  disconnectDemoGroupMessage,
  resolveSelectedSource,
} from "./dataSourceActions";

function source(id: string, ready = true): DataSource {
  return {
    id,
    source_group: "user_connection",
    engine: "postgres",
    display_name: `db ${id}`,
    ready,
    source_type: "user_connection",
    database: id,
    db_path: null,
    schema_path: null,
    connection_id: `conn-${id}`,
    description: "",
    reason: "",
  };
}

describe("confirm messages", () => {
  it("asks plainly when the connection is not in use", () => {
    expect(deleteConnectionMessage(source("a"), false)).toBe('Delete connection "db a"?');
  });

  it("warns when the current chat uses the connection", () => {
    expect(deleteConnectionMessage(source("a"), true)).toBe(
      'Delete connection "db a"? This chat uses it — you can still read the chat, but you won\'t be able to ask follow-ups.',
    );
  });

  it("names the demo group", () => {
    expect(disconnectDemoGroupMessage("bird_interact_a")).toBe("Disconnect bird-interact-a data sources?");
  });
});

describe("resolveSelectedSource", () => {
  const sources = [source("a"), source("b", false)];

  it("returns the selected ready source", () => {
    expect(resolveSelectedSource(sources, "a")?.id).toBe("a");
  });

  it("drops a source that is no longer ready", () => {
    expect(resolveSelectedSource(sources, "b")).toBeNull();
  });

  it("drops a source that is gone", () => {
    expect(resolveSelectedSource(sources, "zzz")).toBeNull();
  });

  it("is Auto without a selection", () => {
    expect(resolveSelectedSource(sources, null)).toBeNull();
  });
});

describe("chatSidebarSources", () => {
  it("uses the app's list even when it is empty", () => {
    expect(chatSidebarSources([], [source("demo")])).toEqual([]);
  });

  it("falls back only when the app passed no list", () => {
    expect(chatSidebarSources(undefined, [source("demo")]).map((s) => s.id)).toEqual(["demo"]);
  });
});

describe("confirmAndDeleteConnection", () => {
  function deps(confirmed: boolean) {
    const calls: string[] = [];
    return {
      calls,
      confirm: (message: string) => {
        calls.push(`confirm:${message}`);
        return confirmed;
      },
      remove: async (id: string) => {
        calls.push(`remove:${id}`);
      },
      refresh: async () => {
        calls.push("refresh");
      },
    };
  }

  it("does nothing when the user declines", async () => {
    const d = deps(false);
    expect(await confirmAndDeleteConnection(source("a"), false, d)).toBe(false);
    expect(d.calls).toEqual(['confirm:Delete connection "db a"?']);
  });

  it("deletes, then refreshes the shared list", async () => {
    const d = deps(true);
    expect(await confirmAndDeleteConnection(source("a"), true, d)).toBe(true);
    expect(d.calls.slice(1)).toEqual(["remove:conn-a", "refresh"]);
    expect(d.calls[0]).toContain("This chat uses it");
  });

  it("skips sources without a saved connection", async () => {
    const d = deps(true);
    expect(await confirmAndDeleteConnection({ ...source("a"), connection_id: null }, false, d)).toBe(false);
    expect(d.calls).toEqual([]);
  });
});
