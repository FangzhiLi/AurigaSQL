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

/** The columns that key a row: the table's primary key when known, else the row's first column. */
export function keyColumns(row: Row | null | undefined, pk?: string[]): string[] {
  if (pk && pk.length > 0) return pk;
  const first = row ? Object.keys(row)[0] : undefined;
  return first === undefined ? [] : [first];
}

/** The key shown as `#<value>` (`#a/b` for a composite key). Postgres orders a row's columns
 *  shortest name first, so pass the primary key columns rather than relying on the first column. */
export function rowKey(row: Row | null | undefined, pk?: string[]): string {
  const columns = keyColumns(row, pk);
  return `#${(columns.length > 0 ? columns : [""]).map((c) => show(row?.[c])).join("/")}`;
}

/** `col value, col value` for a whole row, leaving out the key columns already shown as `#key`. */
function rowValues(row: Row | null | undefined, pk?: string[]): string {
  const key = keyColumns(row, pk);
  return Object.entries(row ?? {})
    .filter(([column]) => !key.includes(column))
    .map(([column, value]) => `${column} ${show(value)}`)
    .join(", ");
}

function withValues(head: string, row: Row | null | undefined, pk?: string[]): string {
  const values = rowValues(row, pk);
  return values ? `${head}: ${values}` : head;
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

/** Plain-text lines for a write's rows: `#1042 status pending → cancelled`,
 *  `#31 inserted: status new, amount 9.50`, `#5 deleted: status done`. */
export function formatRows(kind: string, rows: WriteRow[], columns: string[], pk?: string[]): string[] {
  return rows.map(({ before, after }) => {
    if (kind === "insert" || (!before && after)) return withValues(`${rowKey(after, pk)} inserted`, after, pk);
    if (kind === "delete" || (before && !after)) return withValues(`${rowKey(before, pk)} deleted`, before, pk);
    const changes = columns
      .filter((c) => show(before?.[c]) !== show(after?.[c]))
      .map((c) => `${c} ${show(before?.[c])} → ${show(after?.[c])}`);
    return [rowKey(before ?? after, pk), changes.join(", ")].filter(Boolean).join(" ");
  });
}
