import { useState } from "react";
import { Trash2 } from "lucide-react";
import type { WriteSummary } from "../../state/types";
import { cn } from "../../lib/cn";
import { RowDiffTable } from "./RowDiffTable";
import { diffTable, rowsLabel } from "./rowTable";

/** How many deleted rows show before "Show all". */
export const DELETED_PREVIEW_ROWS = 10;

/** The result of a round that deleted rows: the rows as they were, struck through. They are no
 *  longer in the table, so they come from the write rather than from a query. */
export function DeletedRowsResult({ writes, variant }: { writes: WriteSummary[]; variant: "chat" | "canvas" }) {
  const [all, setAll] = useState(false);
  const total = writes.reduce((n, w) => n + w.rows.length, 0);
  let budget = all ? Infinity : DELETED_PREVIEW_ROWS;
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
        <Trash2 className="h-3.5 w-3.5" />
        <span className="font-semibold text-ink">Deleted rows</span>
        <span className="ml-auto">{rowsLabel(total)}</span>
      </div>
      {parts.map(({ write, rows }) =>
        rows.length > 0 ? (
          <div key={write.writeId} className="flex flex-col gap-1">
            {writes.length > 1 && <div className="text-[11px] font-medium text-muted">{write.table}</div>}
            {/* Tall enough for the first rows without an inner scroll. */}
            <RowDiffTable table={diffTable("delete", rows, write.pk)} tall />
          </div>
        ) : null,
      )}
      {total > DELETED_PREVIEW_ROWS && (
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
