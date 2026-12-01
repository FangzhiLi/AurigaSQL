import type { HistoryItem } from "./conversationHistory";

export type HistoryGroupLabel = "Today" | "Yesterday" | "Previous 7 days" | "Previous 30 days" | "Older";
export type HistoryGroup = { label: HistoryGroupLabel; items: HistoryItem[] };

/** Chats whose title (the short summary when there is one) contains the query. */
export function filterHistoryItems(items: HistoryItem[], query: string): HistoryItem[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return items;
  return items.filter((item) => (item.primary.summary ?? item.primary.title).toLowerCase().includes(needle));
}

function startOfLocalDay(time: number, daysAgo: number): number {
  const date = new Date(time);
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() - daysAgo).getTime();
}

/** Recent chats by local calendar day of their latest activity, newest group first, empty groups dropped. */
export function groupHistoryByTime(items: HistoryItem[], now: number): HistoryGroup[] {
  const bounds: [HistoryGroupLabel, number][] = [
    ["Today", startOfLocalDay(now, 0)],
    ["Yesterday", startOfLocalDay(now, 1)],
    ["Previous 7 days", startOfLocalDay(now, 6)],
    ["Previous 30 days", startOfLocalDay(now, 29)],
    ["Older", Number.NEGATIVE_INFINITY],
  ];
  const groups: HistoryGroup[] = bounds.map(([label]) => ({ label, items: [] }));
  for (const item of items) {
    const index = bounds.findIndex(([, start]) => item.latestAt >= start);
    groups[index]!.items.push(item);
  }
  return groups.filter((group) => group.items.length > 0);
}
