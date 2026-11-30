import { describe, expect, it } from "vitest";
import type { DataSource } from "../api/bff";
import { deleteConnectionMessage, disconnectDemoGroupMessage, resolveSelectedSource } from "./dataSourceActions";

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
