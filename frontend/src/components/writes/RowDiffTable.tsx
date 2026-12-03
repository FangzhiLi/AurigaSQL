import { cn } from "../../lib/cn";
import type { DiffCell, DiffTable } from "./rowTable";

function Old({ value }: { value: string }) {
  return <s className="rounded bg-danger-soft px-1 text-danger">{value}</s>;
}

function New({ value }: { value: string }) {
  return <span className="rounded bg-success-soft px-1 text-success">{value}</span>;
}

function Cell({ cell, change }: { cell: DiffCell; change: "insert" | "delete" | "update" }) {
  if (change === "insert") return <New value={cell.after ?? ""} />;
  if (change === "delete") return <Old value={cell.before ?? ""} />;
  if (cell.before === undefined) return <span>{cell.after}</span>;
  return (
    <>
      <Old value={cell.before} /> <span className="text-faint">→</span> <New value={cell.after ?? ""} />
    </>
  );
}

/** A write's rows as a small table: old values struck in red, new values in green. */
export function RowDiffTable({ table, tall = false }: { table: DiffTable; tall?: boolean }) {
  return (
    <div className={cn("nopan nowheel overflow-auto overscroll-contain rounded-xl border border-line bg-card", tall ? "max-h-[360px]" : "max-h-[220px]")}>
      <table className="w-full border-collapse text-left text-[12px]">
        <thead>
          <tr className="bg-hover/40 text-[11px] text-muted">
            <th className="whitespace-nowrap px-3 py-1 font-semibold">{table.keyHeader}</th>
            {table.columns.map((c) => (
              <th key={c} className="whitespace-nowrap px-3 py-1 font-semibold">{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row, i) => (
            <tr key={i} className="border-t border-line/70">
              <td className="whitespace-nowrap px-3 py-1 text-muted">
                {row.change === "delete" ? <s>{row.key}</s> : row.key}
              </td>
              {row.cells.map((cell, j) => (
                <td key={j} className="whitespace-nowrap px-3 py-1">
                  <Cell cell={cell} change={row.change} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
