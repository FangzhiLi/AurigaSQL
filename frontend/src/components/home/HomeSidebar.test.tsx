import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { reducer } from "../../state/reducer";
import { initialState, type ConversationStatus } from "../../state/types";
import { HomeSidebar } from "./HomeSidebar";
import { CanvasRail } from "../canvas/CanvasRail";
import type { DataEngine, DataSource } from "../../api/bff";
import { dataSectionCollapsed, resetSidebarLayoutForTests, setDataSplit, setHeldDataSplit } from "../../lib/sidebarLayout";

const query = "Compare average credit utilization across customer segments.";

function conversation(id: string, status: ConversationStatus) {
  const state = reducer(initialState, {
    type: "CONVERSATION_STARTED",
    id,
    database: "Credit data",
    databases: ["Credit data"],
    title: id,
    createdAt: 1,
    mode: "agent",
  });
  return { ...state.conversations[0], status };
}

const callbacks = {
  onNewFlow: () => {},
  onOpen: () => {},
};

function submittedChat(title: string, id = "pending") {
  return reducer(initialState, { type: "CHAT_SUBMITTED", id, title, createdAt: 2 }).conversations[0];
}

describe("History loading indicators", () => {
  it("keeps background pending questions visible without selecting them", () => {
    const history = renderToStaticMarkup(
      <HomeSidebar {...callbacks} conversations={[submittedChat("First question", "first"), submittedChat("Second question", "second")]} />,
    );
    expect(history).toContain("First question");
    expect(history).toContain("Second question");
    expect(history).toContain("Choosing a database…");
    expect(history.match(/title="Working"/g)).toHaveLength(2);
    expect(history).not.toContain("No conversations yet.");
    expect(history).not.toContain('aria-current="true"');
  });

  it("selects the submitted question while its database is still being selected", () => {
    const history = renderToStaticMarkup(
      <HomeSidebar {...callbacks} conversations={[submittedChat(query)]} activeConversationId="pending" />,
    );
    expect(history).toContain(query);
    expect(history).toContain("Choosing a database…");
    expect(history).toContain('title="Working"');
    expect(history).toContain('aria-current="true"');
    expect(history.indexOf('title="Working"')).toBeLessThan(history.indexOf(query));
    expect(history).not.toContain("No conversations yet.");
  });

  it("shows loading for starting and running chats even while another chat is selected", () => {
    const history = renderToStaticMarkup(
      <HomeSidebar
        {...callbacks}
        conversations={[conversation("starting", "starting"), conversation("running", "active"), conversation("selected", "done")]}
        activeConversationId="selected"
      />,
    );
    expect(history.match(/title="Working"/g)).toHaveLength(2);
  });

  it("clears the loading indicator for chats that have settled or need input", () => {
    const history = renderToStaticMarkup(
      <HomeSidebar
        {...callbacks}
        conversations={[
          conversation("completed", "done"),
          conversation("clarification", "waiting_user"),
          conversation("stopped", "stopped"),
          conversation("failed", "error"),
        ]}
      />,
    );
    expect(history).not.toContain('title="Working"');
  });
});

/* The chosen History icon set lives in localStorage; stub a window holding one value. */
function useStoredIconStyle(value: string | null) {
  vi.stubGlobal("window", {
    localStorage: { getItem: () => value, setItem: () => {} },
    addEventListener: () => {},
    removeEventListener: () => {},
  });
}

describe("History icons", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const conversations = [conversation("first", "done"), conversation("second", "done")];
  const retroPetsSvg = /<svg viewBox="2 2 36 36" aria-hidden="true"/g;

  it("marks each chat history entry with an icon from the default set", () => {
    const history = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={conversations} />);
    expect(history.match(retroPetsSvg)).toHaveLength(2);
  });

  it("uses the set chosen in Settings", () => {
    useStoredIconStyle("starSketch");
    const history = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={conversations} />);
    expect(history).not.toMatch(retroPetsSvg);
    expect(history.match(/<svg viewBox="0 0 40 40" aria-hidden="true"/g)).toHaveLength(2);
  });

  it("gives a conversation the same icon in chat and canvas", () => {
    const chat = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={conversations.slice(0, 1)} />);
    const canvas = renderToStaticMarkup(<CanvasRail conversations={conversations.slice(0, 1)} activeId={null} onSelectThread={() => {}} />);
    const icon = (html: string) => html.slice(html.indexOf('<svg viewBox="2 2 36 36"'), html.indexOf("</svg>", html.indexOf('<svg viewBox="2 2 36 36"')));
    // Ids from useId differ between renders; compare the drawing itself.
    const strip = (svg: string) => svg.replace(/ha-[^")]+/g, "ID").replace(/class="[^"]*"/, "");
    expect(icon(chat)).not.toBe("");
    expect(strip(icon(chat))).toBe(strip(icon(canvas)));
  });

  it("shows the same avatar immediately, in canvas, and after the backend confirms the chat", () => {
    const submitted = reducer(initialState, { type: "CHAT_SUBMITTED", id: "new", title: query, createdAt: 2 });
    const confirmed = reducer(submitted, {
      type: "CONVERSATION_STARTED", id: "new", provisionalId: "new", title: query,
      database: "Credit data", databases: ["Credit data"], createdAt: 3, mode: "agent",
    });
    const history = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={submitted.conversations} />);
    const canvas = renderToStaticMarkup(<CanvasRail conversations={submitted.conversations} activeId="new" onSelectThread={() => {}} />);
    const started = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={confirmed.conversations} />);
    const icon = (html: string) => html.match(/<svg viewBox="2 2 36 36"[\s\S]*?<\/svg>/)?.[0]
      .replace(/ha-[^"\)]+/g, "ID").replace(/class="[^"]*"/, "");
    expect(history.match(retroPetsSvg)).toHaveLength(1);
    expect(history).not.toContain("rounded-full bg-hover");
    expect(icon(history)).toBe(icon(canvas));
    expect(icon(history)).toBe(icon(started));
  });

  it("shows no icons when turned off, and the canvas keeps its status dot", () => {
    useStoredIconStyle("off");
    const chat = renderToStaticMarkup(
      <HomeSidebar {...callbacks} conversations={[submittedChat(query), ...conversations]} />,
    );
    const canvas = renderToStaticMarkup(<CanvasRail conversations={conversations} activeId={null} onSelectThread={() => {}} />);
    expect(chat).not.toContain("<svg viewBox=");
    expect(chat).not.toContain("rounded-full bg-hover");
    expect(canvas).not.toContain("<svg viewBox=");
    expect(canvas.match(/h-2\.5 w-2\.5 shrink-0 rounded-full/g)).toHaveLength(2);
  });
});

function dataSource(id: string, name: string, engine: DataEngine = "postgres"): DataSource {
  return {
    id,
    source_group: "user_connection",
    engine,
    display_name: name,
    ready: true,
    source_type: "user_connection",
    database: name,
    db_path: null,
    schema_path: null,
    connection_id: `conn-${id}`,
    description: "",
    reason: "",
  };
}

describe("Split sidebar", () => {
  afterEach(resetSidebarLayoutForTests);
  const sources = [dataSource("u1", "PG superhero"), dataSource("u2", "test mysql", "mysql"), dataSource("u3", "warehouse", "duckdb")];
  const chats = [conversation("first-chat", "done"), conversation("second-chat", "done")];

  it("shows Recents and Data source together", () => {
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={chats} dataSources={sources} />);
    expect(html).not.toContain('role="tablist"');
    expect(html).toContain(">Recents<");
    expect(html).toContain('placeholder="Search chats"');
    expect(html).toContain(">Data source<");
    expect(html).toContain("PG superhero");
    expect(html).toContain("first-chat");
    expect(html).toContain('aria-label="Resize data source section"');
    expect(html).not.toContain('placeholder="Filter data sources"');
  });

  it("keeps the Recents header and search out from under the data section", () => {
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={chats} dataSources={sources} />);
    const recents = html.match(/<section aria-label="Recents" class="([^"]*)"/)?.[1] ?? "";
    const data = html.match(/<section aria-label="Data source" class="([^"]*)"/)?.[1] ?? "";
    expect(recents).toMatch(/min-h-\[/);
    expect(data).toContain("min-h-0");
    expect(data).not.toContain("flex-none");
  });

  it("fits the data section to its rows by default", () => {
    // Auto + one folded group should not leave blank space under it.
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={chats} dataSources={sources} />);
    const data = html.match(/<section aria-label="Data source"[^>]*>/)?.[0] ?? "";
    expect(data).toContain('style="max-height:45%"');
  });

  it("caps the data section at the dragged split, still fitting its rows", () => {
    setDataSplit(0.6);
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={chats} dataSources={sources} />);
    const data = html.match(/<section aria-label="Data source"[^>]*>/)?.[0] ?? "";
    expect(data).toContain('style="max-height:60%"');
  });

  it("keeps the height the divider was dragged to, even over a short list", () => {
    setDataSplit(0.6);
    setHeldDataSplit(0.6);
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={chats} dataSources={sources} />);
    const data = html.match(/<section aria-label="Data source"[^>]*>/)?.[0] ?? "";
    expect(data).toContain('style="height:60%"');
  });

  it("gives the no-data guide its full height, with no divider", () => {
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={chats} dataSources={[]} />);
    const data = html.match(/<section aria-label="Data source"[^>]*>/)?.[0] ?? "";
    expect(data).not.toContain("max-height");
    expect(html).not.toContain('aria-label="Resize data source section"');
    expect(html).toContain("No data connected yet");
  });

  it("puts the collapse button inside the heading and names the filter toggle apart from the field", () => {
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={chats} dataSources={sources} />);
    expect(html).toMatch(/<h2[^>]*><button[^>]*aria-expanded="true"/);
    expect(html).not.toMatch(/<button[^>]*aria-expanded[^>]*>(?:(?!<\/button>).)*<h2/);
    expect(html).toContain('aria-label="Show filter"');
  });

  it("names the chat's source when collapsed even if it is no longer connected", () => {
    dataSectionCollapsed.set("collapsed");
    const html = renderToStaticMarkup(
      <HomeSidebar
        {...callbacks}
        conversations={chats}
        dataSources={sources}
        dataSourceMode="chat"
        selectedDataSourceId="deleted-source"
        selectedDataSourceName="old warehouse"
      />,
    );
    expect(html).toContain("old warehouse");
    expect(html).not.toContain(">Auto<");
  });

  it("groups recent chats by time", () => {
    const today = { ...conversation("today-chat", "done"), createdAt: Date.now() };
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={[today, conversation("old-chat", "done")]} />);
    expect(html.indexOf(">Today<")).toBeGreaterThan(-1);
    expect(html.indexOf(">Today<")).toBeLessThan(html.indexOf("today-chat"));
    expect(html.indexOf(">Older<")).toBeLessThan(html.indexOf("old-chat"));
    expect(html.indexOf("today-chat")).toBeLessThan(html.indexOf(">Older<"));
  });

  it("hides the data section without data sources", () => {
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={chats} />);
    expect(html).toContain(">Recents<");
    expect(html).not.toContain(">Data source<");
    expect(html).not.toContain('aria-label="Resize data source section"');
  });

  it("collapses the data section and shows the current pick", () => {
    dataSectionCollapsed.set("collapsed");
    const html = renderToStaticMarkup(
      <HomeSidebar {...callbacks} conversations={chats} dataSources={sources} selectedDataSourceId="u2" />,
    );
    expect(html).toContain(">Data source<");
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("test mysql");
    expect(html).not.toContain("PG superhero");
    // Still draggable: pulling the divider up opens the section.
    expect(html).toContain('aria-label="Resize data source section"');
  });

  it("shows Auto as the pick when collapsed without a selection", () => {
    dataSectionCollapsed.set("collapsed");
    const html = renderToStaticMarkup(<HomeSidebar {...callbacks} conversations={chats} dataSources={sources} />);
    expect(html).toContain(">Auto<");
    expect(html).not.toContain("PG superhero");
  });

  it("opens the data section for a suggestion", () => {
    dataSectionCollapsed.set("collapsed");
    const html = renderToStaticMarkup(
      <HomeSidebar {...callbacks} conversations={chats} dataSources={sources} selectedDataSourceId="u2" suggestedDataSourceId="u1" />,
    );
    expect(html).toContain('aria-expanded="true"');
    expect(html).toContain("Suggested");
  });

  it("passes chat mode through", () => {
    const html = renderToStaticMarkup(
      <HomeSidebar {...callbacks} conversations={chats} dataSources={sources} dataSourceMode="chat" selectedDataSourceId="u1" />,
    );
    expect(html).toContain("This chat");
  });
});
