import type { DataSource, DemoGroupId } from "../api/bff";
import { dialectLabel } from "../components/home/DialectIcon";

/** How many sources a group lists before "Show N more". */
export const GROUP_PREVIEW_COUNT = 4;

const GROUP_ORDER = ["user_connection", "bird", "bird_interact_a"];

export type DataSourceGroup = {
  id: string;
  label: string;
  demo: boolean;
  sources: DataSource[];
  /** Sources in the whole group, before any filter. */
  total: number;
};

export function dataSourceGroupLabel(groupId: string): string {
  if (groupId === "user_connection") return "My Connections";
  if (groupId === "test_write") return "Test data (writable)";
  if (groupId === "bird") return "BIRD";
  if (groupId === "bird_interact_a") return "BIRD-Interact (SQLite Edition)";
  return groupId;
}

export function isDemoGroupId(id: string): id is DemoGroupId {
  return id === "bird" || id === "bird_interact_a";
}

function groupRank(id: string): number {
  const index = GROUP_ORDER.indexOf(id);
  return index === -1 ? GROUP_ORDER.length : index;
}

export function groupDataSources(sources: DataSource[]): DataSourceGroup[] {
  const byGroup = new Map<string, DataSource[]>();
  for (const source of sources) {
    const list = byGroup.get(source.source_group);
    if (list) list.push(source);
    else byGroup.set(source.source_group, [source]);
  }
  return Array.from(byGroup.entries())
    .sort(([a], [b]) => groupRank(a) - groupRank(b) || a.localeCompare(b))
    .map(([id, list]) => ({
      id,
      label: dataSourceGroupLabel(id),
      demo: isDemoGroupId(id),
      sources: list,
      total: list.length,
    }));
}

function matches(source: DataSource, query: string): boolean {
  return [source.display_name, dialectLabel(source.engine), source.engine].some((text) =>
    text.toLowerCase().includes(query),
  );
}

export function filterDataSourceGroups(groups: DataSourceGroup[], query: string): DataSourceGroup[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return groups;
  return groups
    .map((group) => ({ ...group, sources: group.sources.filter((source) => matches(source, needle)) }))
    .filter((group) => group.sources.length > 0);
}

/** Start and end of the first case-insensitive match of `query` in `text`, for highlighting. */
export function matchRange(text: string, query: string): [number, number] | null {
  const needle = query.trim().toLowerCase();
  if (!needle) return null;
  const start = text.toLowerCase().indexOf(needle);
  return start === -1 ? null : [start, start + needle.length];
}

/** What to open so a source's row is rendered: its group, and "Show N more" when it sits past
 *  the preview (failed sources are always shown, so only ready ones count). */
export function revealTargetFor(sources: DataSource[], sourceId: string | null): { groupId: string; expand: boolean } | null {
  if (!sourceId) return null;
  const group = groupDataSources(sources).find((candidate) => candidate.sources.some((source) => source.id === sourceId));
  if (!group) return null;
  const readyIndex = group.sources.filter((source) => source.ready).findIndex((source) => source.id === sourceId);
  return { groupId: group.id, expand: readyIndex >= GROUP_PREVIEW_COUNT };
}
