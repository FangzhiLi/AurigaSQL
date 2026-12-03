import { useState } from "react";
import { Pencil, Plus, Table2, Trash2, Undo } from "lucide-react";
import type { WriteSummary } from "../../state/types";
import { cn } from "../../lib/cn";
import { RowDiffTable } from "./RowDiffTable";
import { diffTable, restoreTable, rowsLabel } from "./rowTable";

/** How many changed rows show before "Show all". */
export const PREVIEW_ROWS = 10;

const TITLES = {
  update: { title: "Updated rows", Icon: Pencil },
  insert: { title: "Added rows", Icon: Plus },
  delete: { title: "Deleted rows", Icon: Trash2 },
} as const;

/** The result of a round that changed data: the rows the writes changed, from the writes themselves
 *  (updates as before → after, added rows in green, deleted rows struck through). With `restore`,
 *  the rows a revert of these writes put back: each write read backwards. */
export function WriteRowsResult({
  writes,
  variant,
  restore = false,
}: {
  writes: WriteSummary[];
  variant: "chat" | "canvas";
  restore?: boolean;
}) {
  const [all, setAll] = useState(false);
  const total = writes.reduce((n, w) => n + w.rows.length, 0);
  const kinds = new Set(writes.map((w) => w.kind));
  const { title, Icon } = restore
    ? { title: "Restored rows", Icon: Undo }
    : kinds.size === 1 ? TITLES[writes[0]!.kind] : { title: "Changed rows", Icon: Table2 };
  let budget = all ? Infinity : PREVIEW_ROWS;
  const parts = writes.map((w) => {
    const rows = w.rows.slice(0, Math.max(0, budget));
    budget -= rows.length;
    return { write: w, rows };
  });
  return (
    <section
      className={cn(
        "flex flex-col gap-2",
        variant === "chat" && "rounded-2xl border border-line bg-card p-4 shadow-sm",
      )}
    >
      <div className="flex items-center gap-1.5 text-[12px] text-muted">
        <Icon className="h-3.5 w-3.5" />
        <span className="font-semibold text-ink">{title}</span>
        <span className="ml-auto">{rowsLabel(total)}</span>
      </div>
      {parts.map(({ write, rows }) =>
        rows.length > 0 ? (
          <div key={write.writeId} className="flex flex-col gap-1">
            {writes.length > 1 && <div className="text-[11px] font-medium text-muted">{write.table}</div>}
            {/* Tall enough for the first rows without an inner scroll. */}
            <RowDiffTable table={restore ? restoreTable(write.kind, rows, write.pk) : diffTable(write.kind, rows, write.pk)} tall />
          </div>
        ) : null,
      )}
      {total > PREVIEW_ROWS && (
        <button
          type="button"
          onClick={() => setAll((open) => !open)}
          className="nodrag nopan self-start rounded-md px-1 text-[12px] font-medium text-muted hover:text-ink"
        >
          {all ? "Show fewer" : `Show all ${rowsLabel(total)}`}
        </button>
      )}
    </section>
  );
}
