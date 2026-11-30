import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { DataSource } from "../../api/bff";
import { SchemaStripView } from "./SchemaStripView";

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

const TABLES = ["superhero", "superpower", "hero_power", "publisher", "race", "alignment", "attribute", "colour", "gender", "hero_attribute"];
const schema = TABLES.map((name) => `Table: public.${name}\nColumns: id integer, name text`).join("\n\n");

function view(overrides: Partial<{ schemaText: string | null; loading: boolean; error: string | null; collapsed: boolean }> = {}) {
  return renderToStaticMarkup(
    <SchemaStripView
      source={pg}
      schemaText={overrides.schemaText === undefined ? schema : overrides.schemaText}
      loading={overrides.loading ?? false}
      error={overrides.error ?? null}
      collapsed={overrides.collapsed ?? false}
      onToggle={() => {}}
      onOpenInCanvas={() => {}}
    />,
  );
}

describe("SchemaStripView", () => {
  it("lists the first eight tables and the rest as a count", () => {
    const html = view();
    for (const name of TABLES.slice(0, 8)) expect(html).toContain(`>${name}<`);
    expect(html).not.toContain(">gender<");
    expect(html).toContain("+2 more");
    expect(html).toContain("PostgreSQL · 10 tables");
    expect(html).toContain("Open in canvas");
    expect(html).toContain('aria-label="Collapse schema"');
  });

  it("collapses to one line", () => {
    const html = view({ collapsed: true });
    expect(html).toContain("· 10 tables");
    expect(html).not.toContain(">superpower<");
    expect(html).toContain('aria-label="Expand schema"');
  });

  it("shows loading and error", () => {
    expect(view({ schemaText: null, loading: true })).toContain("Loading tables…");
    expect(view({ schemaText: null, error: "boom" })).toContain("Schema unavailable");
  });

  it("says table, not tables, for one", () => {
    expect(view({ schemaText: "Table: public.only\nColumns: id integer" })).toContain("PostgreSQL · 1 table<");
  });
});
