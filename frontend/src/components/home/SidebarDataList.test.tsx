import { isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DataEngine, DataSource } from "../../api/bff";
import { groupDataSources } from "../../lib/dataSourceGroups";
import { SettingsContext } from "../../state/settingsContext";
import { DataListView, ResetLine, initialOpenGroups, type DataListMode } from "./SidebarDataList";

function source(id: string, group: string, name: string, engine: DataEngine = "sqlite", ready = true): DataSource {
  return {
    id,
    source_group: group,
    engine,
    display_name: name,
    ready,
    source_type: group === "user_connection" ? "user_connection" : "demo",
    database: name,
    db_path: null,
    schema_path: null,
    connection_id: group === "user_connection" ? `conn-${id}` : null,
    description: "",
    reason: ready ? "" : "password authentication failed",
  };
}

const pg = source("u1", "user_connection", "PG superhero", "postgres");
const mysql = source("u2", "user_connection", "test mysql", "mysql");
const bird = Array.from({ length: 6 }, (_, i) => source(`b${i}`, "bird", i === 0 ? "superhero" : `bird_db_${i}`));

function view(
  sources: DataSource[],
  overrides: Partial<{
    mode: DataListMode;
    selectedSourceId: string | null;
    suggestedSourceId: string | null;
    query: string;
    expandedGroups: Record<string, boolean>;
    showFilter: boolean;
    openAll: boolean;
  }> = {},
  withSettings = false,
) {
  const node = (
    <DataListView
      sources={sources}
      mode={overrides.mode ?? "home"}
      selectedSourceId={overrides.selectedSourceId ?? null}
      suggestedSourceId={overrides.suggestedSourceId ?? null}
      onSelect={() => {}}
      onSelectAuto={() => {}}
      onDeleteConnection={() => {}}
      onDisconnectDemoGroup={() => {}}
      onResetSource={async () => {}}
      showFilter={overrides.showFilter ?? true}
      query={overrides.query ?? ""}
      openGroups={overrides.openAll ? Object.fromEntries(groupDataSources(sources).map((g) => [g.id, true])) : initialOpenGroups(groupDataSources(sources))}
      expandedGroups={overrides.expandedGroups ?? {}}
      onQueryChange={() => {}}
      onToggleGroup={() => {}}
      onShowMore={() => {}}
    />
  );
  return renderToStaticMarkup(
    withSettings ? <SettingsContext.Provider value={() => {}}>{node}</SettingsContext.Provider> : node,
  );
}

describe("DataListView", () => {
  it("shows Auto first and checks it when nothing is selected", () => {
    const html = view([pg, mysql]);
    expect(html.indexOf(">Auto<")).toBeGreaterThan(-1);
    expect(html.indexOf(">Auto<")).toBeLessThan(html.indexOf("PG superhero"));
    expect(html.match(/aria-current="true"/g)).toHaveLength(1);
    expect(html.indexOf('aria-current="true"')).toBeLessThan(html.indexOf(">Auto<"));
    expect(html).toContain("lucide-check");
    expect(html).not.toContain("pick per question");
  });

  it("explains Auto in a hover tooltip, not inline text", () => {
    const html = view([pg, mysql], { selectedSourceId: "u1" });
    expect(html).toContain('title="AurigaSQL picks the best database for each question"');
    expect(html).not.toContain("pick per question");
  });

  it("omits Auto when no source is ready", () => {
    const html = view([source("u9", "user_connection", "staging mysql", "mysql", false)]);
    expect(html).not.toContain(">Auto<");
  });

  it("marks the selected source in home mode", () => {
    const html = view([pg, mysql], { selectedSourceId: "u2" });
    expect(html.match(/aria-current="true"/g)).toHaveLength(1);
    expect(html.indexOf('aria-current="true"')).toBeGreaterThan(html.indexOf("PG superhero"));
    expect(html).not.toContain("This chat");
  });

  it("labels the current chat's source in chat mode", () => {
    const html = view([pg, mysql], { mode: "chat", selectedSourceId: "u1" });
    expect(html).toContain("This chat");
    expect(html).not.toContain('aria-current="true"');
    // A chat's source is fixed: no row offers to start a new chat, and none is a button.
    expect(html).not.toContain("New chat");
    expect(html).toContain("test mysql");
    expect(html).toContain("Auto");
    expect(html).not.toMatch(/<button[^>]*>(?:(?!<\/button>).)*(test mysql|PG superhero|>Auto<)/s);
  });

  it("marks nothing in chat mode while the chat is still choosing", () => {
    const html = view([pg, mysql], { mode: "chat", selectedSourceId: null });
    expect(html).not.toContain("This chat");
    expect(html).not.toContain("New chat");
    expect(html).toContain("PG superhero");
  });

  it("collapses demo groups and caps groups at four", () => {
    const many = Array.from({ length: 6 }, (_, i) => source(`c${i}`, "user_connection", `conn_${i}`));
    const html = view([...many, ...bird]);
    expect(html).toContain("conn_3");
    expect(html).not.toContain("conn_4");
    expect(html).toContain("Show 2 more");
    expect(html).toContain("BIRD");
    expect(html).not.toContain("bird_db_1");
  });

  it("keeps unready sources visible past the cap", () => {
    const many = Array.from({ length: 5 }, (_, i) => source(`c${i}`, "user_connection", `conn_${i}`));
    const broken = source("u9", "user_connection", "staging mysql", "mysql", false);
    const html = view([...many, broken]);
    expect(html).toContain("staging mysql");
    expect(html).toContain("password authentication failed");
    expect(html).not.toContain("conn_4");
    expect(html).toContain("Show 1 more");
  });

  it("shows every source of a group once expanded", () => {
    const many = Array.from({ length: 8 }, (_, i) => source(`c${i}`, "user_connection", `conn_${i}`));
    const html = view(many, { expandedGroups: { user_connection: true } });
    expect(html).toContain("conn_7");
    expect(html).not.toContain("Show 2 more");
  });

  it("lists unready sources with their reason", () => {
    const broken = source("u9", "user_connection", "staging mysql", "mysql", false);
    expect(view([pg, broken])).toContain("password authentication failed");
    expect(view([pg, broken])).not.toContain("Reconnect");
    expect(view([pg, broken], {}, true)).toContain("Reconnect");
  });

  it("shows the filter empty state", () => {
    const html = view([pg, mysql], { query: "snowflake" });
    expect(html).toContain("No data sources match &quot;snowflake&quot;");
    expect(html).toContain("Clear filter");
    expect(html).not.toContain(">Auto<");
  });

  it("opens matching groups while filtering", () => {
    const html = view([pg, ...bird], { query: "sup" });
    expect(html).toContain("PG ");
    expect(html).toContain("1 of 6");
    expect(html).not.toContain("bird_db_1");
    expect(html).not.toContain(">Auto<");
  });

  it("puts the no-data state in a scroll container", () => {
    const html = view([], {}, true);
    const scroller = html.indexOf("overflow-y-auto");
    expect(scroller).toBeGreaterThan(-1);
    expect(scroller).toBeLessThan(html.indexOf("No data connected yet"));
  });

  it("shows the no-data state", () => {
    const html = view([]);
    expect(html).toContain("No data connected yet");
    expect(html).toContain("Connect PostgreSQL, MySQL, DuckDB or SQLite, or try the demo databases.");
    expect(html).not.toContain("Filter data sources");
  });

  it("leaves Add connection to the section header", () => {
    expect(view([pg], {}, true)).not.toContain("Add connection");
  });

  it("hides the filter unless asked", () => {
    expect(view([pg, mysql], { showFilter: false })).not.toContain("Filter data sources");
    expect(view([pg, mysql], { showFilter: true })).toContain("Filter data sources");
  });

  it("offers the empty-state actions only with settings available", () => {
    expect(view([])).not.toContain("Connect a database");
    expect(view([], {}, true)).toContain("Connect a database");
    expect(view([], {}, true)).toContain("Use demo data");
  });

  it("tags the suggested source", () => {
    const html = view([pg, mysql], { selectedSourceId: "u2", suggestedSourceId: "u1" });
    expect(html).toContain("Suggested");
  });

  it("offers delete for connections and disconnect for demo groups", () => {
    const html = view([pg, ...bird]);
    expect(html).toContain('aria-label="Delete PG superhero"');
    expect(html).toContain('title="Disconnect BIRD"');
  });
});

function withWrites(base: DataSource, changes: number, demo_updated = false): DataSource {
  return { ...base, write_state: { writable: true, changes, demo_updated } };
}

/** Every element in a (hook-free) component's output, depth first. */
function elements(node: ReactNode, out: ReactElement<Record<string, unknown>>[] = []) {
  if (Array.isArray(node)) node.forEach((child) => elements(child, out));
  else if (isValidElement<Record<string, unknown>>(node)) {
    out.push(node);
    elements(node.props.children as ReactNode, out);
  }
  return out;
}

function buttonNamed(tree: ReactNode, label: string) {
  const button = elements(tree).find((el) => el.type === "button" && el.props.children === label);
  if (!button) throw new Error(`no ${label} button`);
  return button.props as { onClick: () => void };
}

describe("demo write state in the sidebar, with the reset switch off (the default)", () => {
  it("shows neither Reset nor the change count for a changed demo source", () => {
    const html = view([withWrites(bird[1], 3, true)], { openAll: true });
    expect(html).toContain(bird[1]!.display_name);
    expect(html).not.toContain("Reset to the original data");
    expect(html).not.toMatch(/\d changes?</);
    expect(html).not.toContain("Demo data was updated");
  });
});

describe("demo write state in the sidebar", () => {
  const financial = withWrites(bird[1], 3);
  beforeEach(() => vi.stubEnv("VITE_SHOW_DEMO_RESET", "true"));
  afterEach(() => vi.unstubAllEnvs());

  it("shows the change count and an always-visible Reset button", () => {
    const html = view([pg, financial, bird[2]], { openAll: true });
    expect(html).toContain("3 changes");
    expect(html).toContain('title="Reset to the original data"');
    const button = html.match(/<button[^>]*title="Reset to the original data"[^>]*>/)?.[0] ?? "";
    expect(button).toContain("text-accent");
    expect(button).not.toContain("opacity-0");
  });

  it("says 1 change for one change", () => {
    expect(view([withWrites(bird[1], 1)], { openAll: true })).toContain("1 change<");
  });

  it("shows no Reset for an unchanged source", () => {
    const html = view([withWrites(bird[1], 0), bird[2]], { openAll: true });
    expect(html).not.toContain("Reset to the original data");
    expect(html).not.toMatch(/\d changes?</);
  });

  it("notes a demo update after the change count, with the usual Reset", () => {
    const html = view([withWrites(bird[1], 3, true)], { openAll: true });
    expect(html).toContain("3 changes · Demo data was updated");
    expect(html).toContain('title="Reset to the original data"');
    expect(html).not.toContain("Reset to get it");
  });

  it("shows nothing for a clean source even if flagged updated", () => {
    const html = view([withWrites(bird[1], 0, true)], { openAll: true });
    expect(html).not.toContain("Demo data was updated");
    expect(html).not.toContain("Reset to the original data");
  });

  it("asks before undoing, and Cancel and Reset are wired", () => {
    const calls: string[] = [];
    const line = (confirming: boolean, source = financial) =>
      ResetLine({ source, confirming, busy: false, onCancel: () => calls.push("cancel"), onConfirm: () => calls.push("confirm") });
    expect(renderToStaticMarkup(line(false))).toContain("3 changes");
    const asking = line(true);
    expect(renderToStaticMarkup(asking)).toContain("Undo all 3 changes?");
    buttonNamed(asking, "Cancel").onClick();
    buttonNamed(asking, "Reset").onClick();
    expect(calls).toEqual(["cancel", "confirm"]);
    expect(renderToStaticMarkup(line(true, withWrites(bird[1], 1)))).toContain("Undo 1 change?");
  });

  it("disables the confirm buttons while a reset runs", () => {
    const html = renderToStaticMarkup(ResetLine({ source: financial, confirming: true, busy: true, onCancel() {}, onConfirm() {} }));
    expect(html.match(/disabled=""/g)).toHaveLength(2);
  });

  it("has no read-only or editable hint on any group header", () => {
    const html = view([pg, financial, bird[1], bird[2]], { openAll: true });
    expect(html).not.toContain("read-only");
    expect(html).not.toContain("editable");
    expect(html).not.toContain("AurigaSQL only reads your connections");
    expect(html).not.toContain("data-group-slot");
  });

  it("keeps a hover/focus-revealed Disconnect on a demo header", () => {
    const html = view([financial, bird[2]], { openAll: true });
    const button = html.match(/<button[^>]*aria-label="Disconnect BIRD"[^>]*>/)?.[0] ?? "";
    expect(button).toContain('title="Disconnect BIRD"');
    expect(button).toContain("opacity-0");
    expect(button).toContain("group-hover:opacity-100");
    expect(button).toContain("group-has-[:focus-visible]:opacity-100");
    expect(button).toContain("pointer-events-none");
    expect(button).toContain("group-hover:pointer-events-auto");
    expect(button).toContain("group-has-[:focus-visible]:pointer-events-auto");
  });

  it("shows changes but no Reset on a test_write source", () => {
    const testWrite = { ...source("t1", "test_write", "sandbox"), source_type: "test_write" as const };
    const html = view([withWrites(testWrite, 2)], { openAll: true });
    expect(html).toContain("2 changes");
    expect(html).not.toContain("Reset to the original data");
    expect(html).not.toContain("Demo data was updated");
    const updated = view([withWrites(testWrite, 0, true)], { openAll: true });
    expect(updated).not.toContain("Demo data was updated");
    expect(updated).not.toContain("Reset to the original data");
  });
});
