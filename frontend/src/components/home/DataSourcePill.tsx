import { ChevronDown, Lock, Sparkles, X } from "lucide-react";
import type { DataSource } from "../../api/bff";
import { DialectIcon } from "./DialectIcon";

/** Which data source the next question goes to, in the composer.
 *  Clicking it opens the sidebar's Data tab, where sources are picked and managed. */
export function DataSourcePill(props: {
  source: DataSource | null;
  readOnly?: boolean;
  onClear?: () => void;
  onReveal?: () => void;
}) {
  const { source } = props;

  if (props.readOnly && source) {
    return (
      <span
        title={`This chat uses ${source.display_name}. Start a new chat to switch.`}
        className="inline-flex max-w-[220px] shrink-0 items-center gap-1.5 rounded-full border border-line bg-hover px-2.5 py-1 text-[12.5px] text-muted"
      >
        <Lock className="h-3 w-3 shrink-0" />
        <DialectIcon dialect={source.engine} decorative className="h-3.5 w-3.5 shrink-0" />
        <span className="truncate">{source.display_name}</span>
      </span>
    );
  }

  if (!source) {
    return (
      <button
        type="button"
        onClick={props.onReveal}
        aria-label="Choose data source"
        title="Choose data source"
        className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full border border-accent bg-accent-soft px-3 text-[13px] text-accent transition hover:opacity-90"
      >
        <Sparkles className="h-3.5 w-3.5" />
        <span>Auto</span>
        <ChevronDown className="h-3.5 w-3.5" />
      </button>
    );
  }

  return (
    <span className="inline-flex h-9 max-w-[260px] shrink-0 items-center rounded-full border border-accent bg-accent-soft text-[13px] text-accent">
      <button
        type="button"
        onClick={props.onReveal}
        title="Choose data source"
        className="flex min-w-0 items-center gap-1.5 rounded-l-full py-1 pl-3 pr-1 transition hover:opacity-80"
      >
        <DialectIcon dialect={source.engine} decorative className="h-3.5 w-3.5 shrink-0" />
        <span className="truncate">{source.display_name}</span>
      </button>
      {props.onClear && (
        <button
          type="button"
          onClick={props.onClear}
          aria-label="Clear, use Auto"
          title="Clear, use Auto"
          className="mr-1 flex h-6 w-6 shrink-0 items-center justify-center rounded-full transition hover:bg-card"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      )}
    </span>
  );
}
