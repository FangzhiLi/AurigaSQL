import { describe, expect, it, vi } from "vitest";
import { buildCheckpoints, ProcessTimeline } from "./ProcessTimeline";
import { buildTimeline, type TimelineEvent } from "../../lib/buildTimeline";
import { renderToStaticMarkup } from "react-dom/server";
import { AgentResultPage } from "./AgentResultPage";
import type { Conversation } from "../../state/types";

vi.mock("../../api/bff", () => ({ bff: {} }));

function conv(timeline: TimelineEvent[]): Conversation {
  return {
    id: "t1",
    database: "alien",
    databases: ["alien"],
    mode: "agent",
    canvasWorkId: null,
    parentThreadId: null,
    parentNodeId: null,
    title: "Classify signals by TOLS Category",
    summary: null,
    rawEvents: [],
    timeline,
    pendingQuestion: null,
    status: "done",
    turnInFlight: false,
    sseConnected: false,
    error: null,
    createdAt: 1,
    writes: {},
    pendingRevert: null,
  };
}

describe("buildCheckpoints", () => {
  it("closes a failed schema step and displays its cause instead of loaded schema", () => {
    const events = [
      { type: "schema_inspection", id: "schema", status: "started" },
      { type: "schema_inspection", id: "schema", status: "failed", error: "Database schema inspection failed: database is locked" },
      { type: "error", message: "Database schema inspection failed: database is locked" },
      { type: "done" },
    ] as const;
    const conversation = { ...conv(buildTimeline([...events])), rawEvents: [...events], status: "error" as const,
      error: "Database schema inspection failed: database is locked" };
    const checkpoints = buildCheckpoints(conversation);
    expect(checkpoints).toHaveLength(1);
    expect(checkpoints[0].summary).toBe("Schema inspection failed");
    const html = renderToStaticMarkup(<ProcessTimeline conversation={conversation} openTabIds={[checkpoints[0].nodeId]} onCloseTab={() => {}} />);
    expect(html).toContain("Schema inspection failed");
    expect(html).toContain("database is locked");
    expect(html).not.toContain("Loaded schema");
    const page = renderToStaticMarkup(<AgentResultPage conversation={conversation} conversations={[conversation]}
      onShowProcess={() => {}} onNewFlow={() => {}} onOpen={() => {}} onDeleteConversation={() => {}}
      onAnswer={() => {}} onFollowUp={async () => {}} onConfirmStartupSource={() => {}} onStop={() => {}} />);
    expect(page).toContain("database is locked");
    expect(page).not.toContain("Working on your answer");
    expect(page).not.toContain("animate-pulse");
  });

  it.each([
    ["bird", "demo", "BIRD", "California Schools"],
    ["bird_interact_a", "demo", "BIRD-Interact", "Formula 1"],
    ["user_connection", "user_connection", "My Connections", "Analytics"],
  ])("shows the actual source group and connection above schema tables for %s", (source_group, source_type, group, name) => {
    const conversation = conv([
      { kind: "tool_call", name: "get_schema", args: {} },
      { kind: "tool_response", name: "get_schema", response: "Table: schools\nSchema: CREATE TABLE schools (Zip TEXT)" },
    ]);
    conversation.database = name;
    conversation.source = {
      id: `${source_group}:test`, source_group, source_type, engine: "sqlite", display_name: name,
      ready: true, database: "test", db_path: null, schema_path: null, connection_id: null, description: "", reason: "",
    };
    const checkpoint = buildCheckpoints(conversation)[0];
    const html = renderToStaticMarkup(<ProcessTimeline conversation={conversation} openTabIds={[checkpoint.nodeId]} onCloseTab={() => {}} />);
    expect(html).toContain('aria-label="Schema data source"');
    expect(html).toContain(group);
    expect(html).toContain(name);
    expect(html).toContain("schools");
    expect(html.indexOf(group)).toBeLessThan(html.indexOf(name));
  });

  it("keeps the actual prompt schema inspection ahead of SQL calls in completed Steps", () => {
    const timeline = buildTimeline([
      { type: "schema_inspection", id: "schema", status: "started" },
      { type: "schema_inspection", id: "schema", status: "completed", schema: "CREATE TABLE schools (Zip TEXT)" },
      { type: "runtime_status", status: "running", phase: "waiting_for_model" },
      { type: "tool_call", name: "run_sqlite_readonly", args: { sql: "SELECT Zip FROM schools" } },
      { type: "tool_result", name: "run_sqlite_readonly", result: "Zip\n93726" },
      { type: "done" },
    ]);
    expect(buildCheckpoints(conv(timeline)).map((checkpoint) => checkpoint.label))
      .toEqual(["Inspect database schema", "Run SQL"]);
  });

  it("renders explicit database matching and initial model-wait states", () => {
    const callbacks = {
      onShowProcess() {}, onNewFlow() {}, onOpen() {}, onDeleteConversation() {}, onAnswer() {},
      onFollowUp: async () => {}, onConfirmStartupSource() {}, onStop() {},
    };
    const pending = { ...conv([]), provisional: true, status: "starting" as const };
    const choosing = renderToStaticMarkup(<AgentResultPage {...callbacks} conversation={pending} conversations={[pending]} />);
    expect(choosing).toContain("Choosing a database");
    expect(choosing).not.toContain("Working on this question");
    const waiting = { ...conv([]), status: "active" as const, rawEvents: [
      { type: "runtime_status" as const, status: "running" as const, phase: "waiting_for_model" as const },
    ] };
    const model = renderToStaticMarkup(<AgentResultPage {...callbacks} conversation={waiting} conversations={[waiting]} />);
    expect(model).toContain("Planning your query");
    expect(model).not.toContain("Waiting for model response");
    expect(model).not.toContain("Exploring the database");
  });
  it("keeps a result-page details checkpoint when only SQL output remains visible", () => {
    const checkpoints = buildCheckpoints(
      conv([
        { kind: "thinking", text: "Group signals by category" },
        { kind: "tool_call", name: "execute_sql", args: { sql: "SELECT tols_category, COUNT(*) FROM signals GROUP BY 1" } },
        { kind: "tool_response", name: "execute_sql", response: "tols_category | count\nLow | 957" },
      ]),
    );

    expect(checkpoints).toHaveLength(1);
    expect(checkpoints[0]).toMatchObject({
      label: "Run SQL",
      toolName: "execute_sql",
    });
  });

  it("keeps a final SQL checkpoint for completed agent answers", () => {
    const checkpoints = buildCheckpoints(
      conv([
        { kind: "tool_call", name: "execute_sql", args: { sql: "SELECT 1" } },
        { kind: "tool_response", name: "execute_sql", response: "x\n1" },
        { kind: "tool_call", name: "submit_sql", args: { sql: "SELECT 1" } },
      ]),
    );

    expect(checkpoints.map((checkpoint) => checkpoint.toolName)).toContain("submit_sql");
  });
});
