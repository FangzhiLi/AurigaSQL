import { useMemo } from "react";
import { ChevronDown, ChevronUp, Table2, Workflow } from "lucide-react";
import type { DataSource } from "../../api/bff";
import { parseSchemaGraph } from "../../lib/schemaGraph";
import { DialectIcon, dialectLabel } from "./DialectIcon";

const TABLE_PREVIEW_COUNT = 8;

function tablesLabel(count: number): string {
  return `${count} ${count === 1 ? "table" : "tables"}`;
}

export function SchemaStripView(props: {
  source: DataSource;
  schemaText: string | null;
  loading: boolean;
  error: string | null;
  collapsed: boolean;
  onToggle: () => void;
  onOpenInCanvas?: () => void;
}) {
  const graph = useMemo(() => (props.schemaText?.trim() ? parseSchemaGraph(props.schemaText) : null), [props.schemaText]);
  const tables = graph?.tables ?? [];
  const status = props.loading
    ? "Loading tables…"
    : props.error
      ? "Schema unavailable"
      : `${dialectLabel(props.source.engine)} · ${tablesLabel(tables.length)}`;
  const name = (
    <>
      <DialectIcon dialect={props.source.engine} decorative className="h-3.5 w-3.5 shrink-0" />
      <span className="truncate text-[13.5px] font-medium text-ink">{props.source.display_name}</span>
    </>
  );

  if (props.collapsed) {
    return (
      <section className="flex items-center gap-2 rounded-2xl border border-line bg-card px-3.5 py-2 text-[12.5px]">
        {name}
        <span className="shrink-0 text-muted">
          {props.loading || props.error ? status : `· ${tablesLabel(tables.length)}`}
        </span>
        <button
          type="button"
          onClick={props.onToggle}
          aria-label="Expand schema"
          title="Expand schema"
          className="ml-auto flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-muted transition hover:bg-hover hover:text-ink"
        >
          <ChevronDown className="h-4 w-4" />
        </button>
      </section>
    );
  }

  const hidden = Math.max(0, tables.length - TABLE_PREVIEW_COUNT);
  return (
    <section className="rounded-[18px] border border-line bg-card px-4 py-3">
      <div className="flex min-w-0 items-center gap-2">
        {name}
        <span className={props.error ? "shrink-0 text-[12px] text-danger" : "shrink-0 text-[12px] text-muted"}>{status}</span>
        <span className="ml-auto flex shrink-0 items-center gap-2">
          {props.onOpenInCanvas && (
            <button
              type="button"
              onClick={props.onOpenInCanvas}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[12px] text-accent transition hover:bg-hover"
            >
              <Workflow className="h-3.5 w-3.5" />
              Open in canvas
            </button>
          )}
          <button
            type="button"
            onClick={props.onToggle}
            aria-label="Collapse schema"
            title="Collapse schema"
            className="flex h-6 w-6 items-center justify-center rounded-md text-muted transition hover:bg-hover hover:text-ink"
          >
            <ChevronUp className="h-4 w-4" />
          </button>
        </span>
      </div>
      {tables.length > 0 && (
        <div className="mt-2.5 flex flex-wrap gap-1.5">
          {tables.slice(0, TABLE_PREVIEW_COUNT).map((table) => (
            <span
              key={table.name}
              className="inline-flex items-center gap-1 rounded-lg border border-line bg-hover/60 px-2 py-0.5 text-[12px] text-muted"
            >
              <Table2 className="h-3 w-3 shrink-0" />
              <span>{table.name}</span>
            </span>
          ))}
          {hidden > 0 && <span className="rounded-lg px-1.5 py-0.5 text-[12px] text-faint">{`+${hidden} more`}</span>}
        </div>
      )}
    </section>
  );
}
