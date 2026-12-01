import type { WriteRow } from "../../state/types";

type Row = Record<string, unknown>;

/** A cell value as text. The backend wraps Postgres numeric and timestamp values as
 *  {"$decimal": "12.50"} / {"$ts": "..."}; those show as their plain string. */
export function show(value: unknown): string {
  if (value === null || value === undefined) return "NULL";
  if (typeof value === "object") {
    const keys = Object.keys(value as object);
    const inner = keys.length === 1 ? (value as Record<string, unknown>)[keys[0]!] : undefined;
    if ((keys[0] === "$decimal" || keys[0] === "$ts") && typeof inner === "string") return inner;
    return JSON.stringify(value);
  }
  return String(value);
}

/** The key shown as `#<value>`: the first column of the row object (the table's key column leads). */
export function rowKey(row: Row | null | undefined): string {
  const first = row ? Object.values(row)[0] : undefined;
  return `#${show(first)}`;
}

/** Columns whose value differs between before and after in any row, in first-seen order. */
export function changedColumns(rows: WriteRow[]): string[] {
  const out: string[] = [];
  for (const { before, after } of rows) {
    if (!before || !after) continue;
    for (const column of Object.keys({ ...before, ...after })) {
      if (!out.includes(column) && show(before[column]) !== show(after[column])) out.push(column);
    }
  }
  return out;
}

/** Plain-text lines for a write's rows: `#1042 status pending → cancelled`, `#1042 inserted`, `#1042 deleted`. */
export function formatRows(kind: string, rows: WriteRow[], columns: string[]): string[] {
  return rows.map(({ before, after }) => {
    if (kind === "insert" || (!before && after)) return `${rowKey(after)} inserted`;
    if (kind === "delete" || (before && !after)) return `${rowKey(before)} deleted`;
    const changes = columns
      .filter((c) => show(before?.[c]) !== show(after?.[c]))
      .map((c) => `${c} ${show(before?.[c])} → ${show(after?.[c])}`);
    return [rowKey(before ?? after), changes.join(", ")].filter(Boolean).join(" ");
  });
}
