import { describe, expect, it } from "vitest";
import type { DataEngine, DataSource } from "../api/bff";
import { dataSourceGroupLabel, filterDataSourceGroups, groupDataSources, matchRange, revealTargetFor } from "./dataSourceGroups";

function source(id: string, group: string, name: string, engine: DataEngine, ready = true): DataSource {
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

const sources = [
  source("b1", "bird", "superhero", "sqlite"),
  source("u1", "user_connection", "PG superhero", "postgres"),
  source("i1", "bird_interact_a", "superhero_interact", "sqlite"),
  source("u2", "user_connection", "test mysql", "mysql"),
  source("b2", "bird", "california_schools", "sqlite"),
];

describe("groupDataSources", () => {
  it("orders groups as connections, BIRD, BIRD-Interact", () => {
    const groups = groupDataSources(sources);
    expect(groups.map((group) => group.id)).toEqual(["user_connection", "bird", "bird_interact_a"]);
    expect(groups.map((group) => group.label)).toEqual(["My Connections", "BIRD", "BIRD-Interact (SQLite Edition)"]);
    expect(groups.map((group) => group.demo)).toEqual([false, true, true]);
    expect(groups[1].sources.map((s) => s.id)).toEqual(["b1", "b2"]);
    expect(groups[1].total).toBe(2);
  });

  it("puts unknown groups last, alphabetically, labelled by id", () => {
    const groups = groupDataSources([source("z", "zeta", "z", "duckdb"), source("a", "alpha", "a", "duckdb"), ...sources]);
    expect(groups.map((group) => group.id)).toEqual(["user_connection", "bird", "bird_interact_a", "alpha", "zeta"]);
    expect(dataSourceGroupLabel("zeta")).toBe("zeta");
    expect(dataSourceGroupLabel("test_write")).toBe("Test data");
  });
});

describe("filterDataSourceGroups", () => {
  const groups = groupDataSources(sources);

  it("filters by name, case-insensitively and trimmed", () => {
    const filtered = filterDataSourceGroups(groups, "  SUP ");
    expect(filtered.map((group) => group.id)).toEqual(["user_connection", "bird", "bird_interact_a"]);
    expect(filtered[0].sources.map((s) => s.display_name)).toEqual(["PG superhero"]);
    expect(filtered[0].total).toBe(2);
  });

  it("filters by engine label", () => {
    for (const query of ["postgres", "PostgreSQL"]) {
      const filtered = filterDataSourceGroups(groups, query);
      expect(filtered.flatMap((group) => group.sources.map((s) => s.id))).toEqual(["u1"]);
    }
  });

  it("drops groups without matches", () => {
    expect(filterDataSourceGroups(groups, "zzz")).toEqual([]);
  });

  it("returns the groups unchanged for a blank query", () => {
    expect(filterDataSourceGroups(groups, "   ")).toBe(groups);
  });
});

describe("matchRange", () => {
  it("finds the first match ignoring case", () => {
    expect(matchRange("PG superhero", "SUP")).toEqual([3, 6]);
  });

  it("returns null without a match or query", () => {
    expect(matchRange("PG superhero", "xyz")).toBeNull();
    expect(matchRange("PG superhero", " ")).toBeNull();
  });
});

describe("revealTargetFor", () => {
  const many = [
    source("u1", "user_connection", "PG superhero", "postgres"),
    ...Array.from({ length: 6 }, (_, i) => source(`d${i}`, "bird", `demo_${i}`, "sqlite")),
  ];

  it("opens the group and expands past the preview for a hidden source", () => {
    expect(revealTargetFor(many, "d5")).toEqual({ groupId: "bird", expand: true });
  });

  it("opens the group without expanding for a source in the preview", () => {
    expect(revealTargetFor(many, "d1")).toEqual({ groupId: "bird", expand: false });
  });

  it("returns null for Auto or an unknown source", () => {
    expect(revealTargetFor(many, null)).toBeNull();
    expect(revealTargetFor(many, "nope")).toBeNull();
  });
});
