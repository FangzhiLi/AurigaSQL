import { describe, expect, it } from "vitest";
import type { HistoryItem } from "./conversationHistory";
import { filterHistoryItems, groupHistoryByTime } from "./historyGroups";

function item(key: string, title: string, latestAt: number, summary: string | null = null): HistoryItem {
  const conversation = { id: key, title, summary, createdAt: latestAt } as HistoryItem["primary"];
  return { key, primary: conversation, latest: conversation, conversations: [conversation], latestAt };
}

const now = new Date(2026, 10, 30, 10, 0).getTime(); // local time
const at = (daysAgo: number, hour: number, minute = 0) => new Date(2026, 10, 30 - daysAgo, hour, minute).getTime();

describe("filterHistoryItems", () => {
  const items = [item("a", "Which publisher has the most heroes?", now, "Publishers with the most heroes"), item("b", "Top customers by order value", now)];

  it("filters by summary or title, trimmed and case-insensitive", () => {
    expect(filterHistoryItems(items, "  PUBLISHERS ").map((i) => i.key)).toEqual(["a"]);
    expect(filterHistoryItems(items, "order").map((i) => i.key)).toEqual(["b"]);
    expect(filterHistoryItems(items, "   ")).toBe(items);
  });
});

describe("groupHistoryByTime", () => {
  it("groups by local day with fixed boundaries", () => {
    const items = [
      item("today", "t", at(0, 0, 1)),
      item("yesterday", "y", at(1, 23, 59)),
      item("week", "w", at(3, 12)),
      item("week-edge", "we", at(6, 0, 1)),
      item("month", "m", at(20, 12)),
      item("month-edge", "me", at(29, 0, 1)),
      item("older", "o", at(40, 12)),
    ];
    expect(groupHistoryByTime(items, now).map((g) => [g.label, g.items.map((i) => i.key)])).toEqual([
      ["Today", ["today"]],
      ["Yesterday", ["yesterday"]],
      ["Previous 7 days", ["week", "week-edge"]],
      ["Previous 30 days", ["month", "month-edge"]],
      ["Older", ["older"]],
    ]);
  });

  it("drops empty groups and keeps order", () => {
    const items = [item("b", "b", at(0, 9)), item("a", "a", at(0, 8)), item("c", "c", at(40, 1))];
    expect(groupHistoryByTime(items, now).map((g) => [g.label, g.items.map((i) => i.key)])).toEqual([
      ["Today", ["b", "a"]],
      ["Older", ["c"]],
    ]);
  });
});
