import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { DataSource } from "../../api/bff";
import { DataSourcePill } from "./DataSourcePill";

const pg: DataSource = {
  id: "u1",
  source_group: "user_connection",
  engine: "postgres",
  display_name: "PG superhero",
  ready: true,
  source_type: "user_connection",
  database: "superhero",
  db_path: null,
  schema_path: null,
  connection_id: "conn-u1",
  description: "",
  reason: "",
};

describe("DataSourcePill", () => {
  it("shows Auto without a clear button", () => {
    const html = renderToStaticMarkup(<DataSourcePill source={null} onReveal={() => {}} />);
    expect(html).toContain(">Auto<");
    expect(html).toContain('aria-label="Choose data source"');
    expect(html).not.toContain("Clear, use Auto");
  });

  it("has no dropdown arrow, since it opens the sidebar rather than a menu", () => {
    const html = renderToStaticMarkup(<DataSourcePill source={null} onReveal={() => {}} />);
    expect(html).not.toContain("lucide-chevron-down");
  });

  it("shows the source with a clear button", () => {
    const html = renderToStaticMarkup(<DataSourcePill source={pg} onReveal={() => {}} onClear={() => {}} />);
    expect(html).toContain("PG superhero");
    expect(html).toContain('aria-label="Clear, use Auto"');
  });

  it("is read-only in a chat", () => {
    const html = renderToStaticMarkup(<DataSourcePill source={pg} readOnly />);
    expect(html).toContain("PG superhero");
    expect(html).not.toContain("Clear, use Auto");
    expect(html).toContain('title="This chat uses PG superhero. Start a new chat to switch."');
    expect(html).not.toContain("<button");
    expect(html).not.toContain("lucide-lock");
  });
});
