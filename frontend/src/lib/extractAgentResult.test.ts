import { describe, expect, it } from "vitest";
import { extractAgentResult } from "./extractAgentResult";
import { buildTimeline, type RawAgentEvent, type TimelineEvent } from "./buildTimeline";
import type { Conversation } from "../state/types";

function conv(timeline: TimelineEvent[], title = "q"): Conversation {
  return {
    id: "t1",
    database: "db1",
    databases: ["db1"],
    mode: "agent",
    canvasWorkId: null,
    parentThreadId: null,
    parentNodeId: null,
    title,
    summary: null,
    rawEvents: [],
    timeline,
    pendingQuestion: null,
    status: "active",
    turnInFlight: false,
    sseConnected: true,
    error: null,
    createdAt: 1,
    writes: {},
    pendingRevert: null,
  };
}

const TABLE = "id | name\n------\n1 | a\n2 | b";

describe("extractAgentResult", () => {
  it("returns nulls for an empty timeline (only the synthesized question)", () => {
    const r = extractAgentResult(conv([]));
    expect(r).toMatchObject({ answerText: null, sql: null, result: null, steps: 0, currentStep: null });
  });

  it("reports the latest reasoning/tool step as a friendly live label", () => {
    expect(extractAgentResult(conv([{ kind: "thinking", text: "hmm" }])).currentStep).toBe("Thinking");
    expect(
      extractAgentResult(
        conv([{ kind: "tool_call", name: "execute_sql", args: { sql: "SELECT 1" } }]),
      ).currentStep,
    ).toBe("Running SQL");
    expect(
      extractAgentResult(conv([{ kind: "tool_call", name: "get_schema", args: {} }])).currentStep,
    ).toBe("Reading the schema");
  });

  it("attaches the executed result to the submitted SQL and counts process steps", () => {
    const timeline: TimelineEvent[] = [
      { kind: "thinking", text: "look at schema" },
      { kind: "tool_call", name: "execute_sql", args: { sql: "SELECT * FROM t" } },
      { kind: "tool_response", name: "execute_sql", response: TABLE },
      { kind: "final", text: "Here are the rows." },
      { kind: "tool_call", name: "submit_sql", args: { sql: "SELECT * FROM t" } },
    ];
    const r = extractAgentResult(conv(timeline));
    expect(r.sql).toBe("SELECT * FROM t");
    expect(r.result).toBe(TABLE);
    expect(r.answerText).toBe("Here are the rows.");
    expect(r.steps).toBe(1); // preparatory thinking is downgraded; execute_sql remains visible
  });

  it("advances the live label after a tool completes and while final results are prepared", () => {
    for (const [name, expected] of [
      ["list_sqlite_tables", "Writing SQL"],
      ["run_sqlite_readonly", "Reviewing query results"],
      ["validate_sqlite_query", "Preparing the answer"],
    ]) {
      expect(extractAgentResult(conv([
        { kind: "tool_call", name, args: {} }, { kind: "tool_response", name, response: "ok" },
      ])).currentStep).toBe(expected);
    }
    const preparing = {
      ...conv([]),
      rawEvents: [{ type: "runtime_status" as const, status: "running" as const, phase: "preparing_result" as const }],
    };
    expect(extractAgentResult(preparing).currentStep).toBe("Preparing results");
    expect(extractAgentResult({ ...preparing, rawEvents: [...preparing.rawEvents, { type: "user_message", text: "next" }] }).currentStep).toBeNull();
  });

  it("does not carry a previous round's tool status into a new question", () => {
    expect(extractAgentResult(conv([
      { kind: "tool_call", name: "validate_sqlite_query", args: {} },
      { kind: "tool_response", name: "validate_sqlite_query", response: "ok" },
      { kind: "user_msg", text: "next question" },
    ])).currentStep).toBeNull();
  });

  it("reports the initial model wait and replaces it as soon as a real tool starts", () => {
    const rawEvents: RawAgentEvent[] = [
      { type: "schema_inspection", id: "schema", status: "started" },
      { type: "schema_inspection", id: "schema", status: "completed", schema: "CREATE TABLE schools (Zip TEXT)" },
      { type: "runtime_status", status: "running", phase: "waiting_for_model" },
    ];
    const state = () => ({ ...conv(buildTimeline(rawEvents)), rawEvents });
    expect(extractAgentResult(state()).currentStep).toBe("Planning your query");
    rawEvents.push({ type: "tool_call", name: "run_sqlite_readonly", args: { sql: "SELECT Zip FROM schools" } });
    expect(extractAgentResult(state()).currentStep).toBe("Running SQL");
    rawEvents.push({ type: "tool_result", name: "run_sqlite_readonly", result: TABLE });
    expect(extractAgentResult(state()).currentStep).toBe("Reviewing query results");
    rawEvents.push({ type: "runtime_status", status: "running", phase: "waiting_for_model" });
    expect(extractAgentResult(state()).currentStep).toBe("Reviewing query results");
  });

  it("strips the [SYSTEM NOTE: Remaining budget …] hint from the result", () => {
    const timeline: TimelineEvent[] = [
      { kind: "tool_call", name: "execute_sql", args: { sql: "SELECT 1" } },
      {
        kind: "tool_response",
        name: "execute_sql",
        response: `${TABLE}\n\n[SYSTEM NOTE: Remaining budget: 995.0/999.0]`,
      },
    ];
    const r = extractAgentResult(conv(timeline));
    expect(r.result).toBe(TABLE);
    expect(r.result).not.toContain("Remaining budget");
  });

  it("falls back to the latest execute_sql result while no SQL has been submitted yet", () => {
    const timeline: TimelineEvent[] = [
      { kind: "tool_call", name: "execute_sql", args: { sql: "SELECT 1" } },
      { kind: "tool_response", name: "execute_sql", response: TABLE },
    ];
    const r = extractAgentResult(conv(timeline));
    expect(r.sql).toBe("SELECT 1");
    expect(r.result).toBe(TABLE);
    expect(r.answerText).toBeNull();
  });

  it("does not treat a last tool result as final after a turn ends without an answer", () => {
    const timeline: TimelineEvent[] = [
      { kind: "tool_call", name: "run_postgres_readonly", args: { sql: "SELECT datname FROM pg_database" } },
      { kind: "tool_response", name: "run_postgres_readonly", response: TABLE },
    ];
    const r = extractAgentResult({ ...conv(timeline), status: "done" });
    expect(r.sql).toBeNull();
    expect(r.result).toBeNull();
  });
});
