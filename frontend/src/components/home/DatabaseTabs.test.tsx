import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { DataSource } from "../../api/bff";
import { DataSourceTabs } from "./DatabaseTabs";

const bird: DataSource = {
  id: "bird:financial",
  source_group: "bird",
  source_type: "demo",
  engine: "sqlite",
  display_name: "Financial",
  ready: true,
  database: "financial",
  db_path: null,
  schema_path: null,
  connection_id: null,
  description: "",
  reason: "",
};

describe("DataSourceTabs", () => {
  const defaults = {
    selectedSourceId: null,
    onSelectSource: () => {},
    onSelectAutoSource: () => {},
    onDisconnectDemoGroup: () => {},
    highlight: false,
  };

  it("puts Auto in its own row above the BIRD heading and source when only BIRD is connected", () => {
    const html = renderToStaticMarkup(<DataSourceTabs {...defaults} sources={[bird]} />);
    expect(html).toMatch(/aria-pressed="true"[^>]*>[\s\S]*?<span>Auto<\/span><\/button><\/div>[\s\S]*?>BIRD<\/div>/);
    expect(html).toContain('title="Disconnect BIRD"');
  });

  it("shows one Auto above the demo and custom groups when a database is selected", () => {
    const custom: DataSource = {
      ...bird,
      id: "connection:inventory",
      source_group: "user_connection",
      source_type: "user_connection",
      display_name: "Inventory",
    };
    const html = renderToStaticMarkup(
      <DataSourceTabs {...defaults} sources={[bird, custom]} selectedSourceId={custom.id} />,
    );
    expect(html.match(/<span>Auto<\/span>/g)).toHaveLength(1);
    expect(html).toMatch(/aria-pressed="false"[^>]*>[\s\S]*?<span>Auto<\/span><\/button><\/div>[\s\S]*?>BIRD<\/div>[\s\S]*?>My Connections<\/div>/);
  });

  it("omits Auto without a ready database or a selection handler", () => {
    const unavailable = renderToStaticMarkup(<DataSourceTabs {...defaults} sources={[{ ...bird, ready: false }]} />);
    const noHandler = renderToStaticMarkup(<DataSourceTabs {...defaults} sources={[bird]} onSelectAutoSource={undefined} />);
    expect(unavailable).not.toContain("<span>Auto</span>");
    expect(noHandler).not.toContain("<span>Auto</span>");
  });
});
