import { useEffect, useMemo, useRef, useState, type ReactNode, type Ref } from "react";
import { AlertCircle, ArrowRight, Check, ChevronDown, ChevronRight, Database, Lock, Pencil, Search, Sparkles, Trash2, Undo, Unplug, X } from "lucide-react";
import type { DataSource, DemoGroupId } from "../../api/bff";
import { cn } from "../../lib/cn";
import {
  filterDataSourceGroups,
  GROUP_PREVIEW_COUNT,
  groupDataSources,
  isDemoGroupId,
  matchRange,
  revealTargetFor,
  type DataSourceGroup,
} from "../../lib/dataSourceGroups";
import { useOpenSettings } from "../../state/settingsContext";
import { DialectIcon } from "./DialectIcon";

/** "home" picks the source for the next question; "chat" belongs to an open conversation,
 *  whose source is fixed, so picking a source starts a new chat instead. */
export type DataListMode = "home" | "chat";

type DataListProps = {
  sources: DataSource[];
  mode: DataListMode;
  /** home: the picked source (null = Auto). chat: the conversation's source (null = not chosen yet). */
  selectedSourceId: string | null;
  suggestedSourceId?: string | null;
  onSelect: (source: DataSource) => void;
  onSelectAuto: () => void;
  onDeleteConnection?: (source: DataSource) => void;
  onDisconnectDemoGroup?: (groupId: DemoGroupId) => void;
  /** Put a demo source back to its original data. Rejects on failure; the caller shows why. */
  onResetSource?: (source: DataSource) => Promise<void>;
  /** Show the filter field. The sidebar toggles it from the section header; defaults to shown. */
  showFilter?: boolean;
  /** Changing this scrolls the picked row (or the chat's source) into view. */
  scrollToSelectedToken?: number;
};

type ViewState = {
  filterInputRef?: Ref<HTMLInputElement>;
  query: string;
  openGroups: Record<string, boolean>;
  expandedGroups: Record<string, boolean>;
  onQueryChange: (query: string) => void;
  onToggleGroup: (groupId: string) => void;
  onShowMore: (groupId: string) => void;
};

const ROW = "flex w-full min-w-0 items-center gap-2.5 rounded-[9px] px-2.5 py-[7px] text-left text-[13px] transition-colors";
const HOVER_ACTION =
  "flex h-6 shrink-0 items-center gap-1 rounded-md px-1 text-[11px] text-muted opacity-0 transition hover:bg-hover hover:text-ink focus-visible:opacity-100 group-hover:opacity-100";

/** Demo groups start collapsed; everything else starts open. */
export function initialOpenGroups(groups: DataSourceGroup[]): Record<string, boolean> {
  return Object.fromEntries(groups.map((group) => [group.id, !group.demo]));
}

export function Highlighted({ text, query }: { text: string; query: string }) {
  const range = matchRange(text, query);
  if (!range) return <>{text}</>;
  return (
    <>
      {text.slice(0, range[0])}
      <mark className="bg-transparent font-semibold text-accent">{text.slice(range[0], range[1])}</mark>
      {text.slice(range[1])}
    </>
  );
}

function ThisChatTag() {
  return <span className="rounded-full bg-accent px-1.5 py-px text-[10px] font-semibold text-accent-ink">This chat</span>;
}

function NewChatHint() {
  return (
    <span className="ml-auto hidden shrink-0 items-center gap-1 text-[11px] font-medium text-accent group-hover:inline-flex">
      New chat
      <ArrowRight className="h-3 w-3" />
    </span>
  );
}

function AutoRow(props: DataListProps) {
  const chat = props.mode === "chat";
  const selected = !chat && props.selectedSourceId === null;
  return (
    <button
      type="button"
      onClick={props.onSelectAuto}
      aria-current={selected ? "true" : undefined}
      // On the chat page this row starts a new chat; on home the tooltip explains what Auto does.
      title={chat ? "New chat with Auto" : "AurigaSQL picks the best database for each question"}
      className={cn("group", ROW, selected ? "bg-accent-soft font-medium text-accent" : "text-ink hover:bg-hover")}
    >
      <Sparkles className="h-3.5 w-3.5 shrink-0 text-accent" />
      <span className="truncate">Auto</span>
      {selected ? <Check className="ml-auto h-3.5 w-3.5 shrink-0" /> : chat ? <NewChatHint /> : null}
    </button>
  );
}

function changesLabel(count: number) {
  return `${count} ${count === 1 ? "change" : "changes"}`;
}

/** A demo copy that differs from the original: it has changes made by the user. */
function needsReset(source: DataSource) {
  const state = source.write_state;
  return !!state && state.changes > 0;
}

/** Second line of a changed source: the change count, or the inline "undo all?" confirm. */
export function ResetLine(props: {
  source: DataSource;
  confirming: boolean;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const changes = props.source.write_state?.changes ?? 0;
  const indent = "flex min-h-6 items-center gap-1.5 pb-1 pl-[34px] pr-2.5 text-[11px]";
  if (!props.confirming) {
    const updated = props.source.source_type === "demo" && props.source.write_state?.demo_updated;
    return (
      <div className={cn(indent, "text-accent")}>
        <Pencil className="h-3 w-3 shrink-0" />
        <span>{changesLabel(changes)}{updated ? " · Demo data was updated" : ""}</span>
      </div>
    );
  }
  const question = changes === 1 ? "Undo 1 change?" : `Undo all ${changes} changes?`;
  return (
    <div className={cn(indent, "gap-1")}>
      <span className="mr-auto text-muted">{question}</span>
      <button
        type="button"
        disabled={props.busy}
        onClick={props.onCancel}
        className="rounded-full border border-line bg-card px-2.5 py-0.5 text-[11px] text-ink transition hover:bg-hover disabled:opacity-50"
      >
        Cancel
      </button>
      <button
        type="button"
        disabled={props.busy}
        onClick={props.onConfirm}
        className="rounded-full bg-accent px-2.5 py-0.5 text-[11px] font-medium text-accent-ink transition hover:opacity-90 disabled:opacity-50"
      >
        Reset
      </button>
    </div>
  );
}

function SourceRow(props: DataListProps & { source: DataSource; query: string }) {
  const openSettings = useOpenSettings();
  const { source } = props;
  const chat = props.mode === "chat";
  const isCurrent = props.selectedSourceId === source.id;
  const suggested = props.suggestedSourceId === source.id && !isCurrent;
  const name = <Highlighted text={source.display_name} query={props.query} />;
  const [confirming, setConfirming] = useState(false);
  const [resetting, setResetting] = useState(false);
  // The reset endpoint only accepts demo sources, so test_write sources never get Reset.
  const resettable = !!props.onResetSource && source.source_type === "demo" && needsReset(source);
  // A row that stops being resettable (e.g. after a reset elsewhere) must not keep a stale confirm open.
  useEffect(() => {
    if (!resettable) setConfirming(false);
  }, [resettable]);

  async function confirmReset() {
    if (!props.onResetSource) return;
    setResetting(true);
    try {
      await props.onResetSource(source);
      setConfirming(false);
    } catch {
      // The caller already told the user why; keep the confirm open so they can retry or cancel.
    } finally {
      setResetting(false);
    }
  }

  if (!source.ready) {
    return (
      <div data-source-id={source.id} className={cn(ROW, "flex-col items-stretch gap-0.5 text-faint")} title={source.reason || undefined}>
        <span className="flex min-w-0 items-center gap-2.5">
          <AlertCircle className="h-3.5 w-3.5 shrink-0 text-danger" />
          <span className="truncate">{name}</span>
          {openSettings && source.connection_id && (
            <button
              type="button"
              onClick={() => openSettings("connections", { connectionId: source.connection_id ?? undefined })}
              className="ml-auto shrink-0 text-[11px] font-medium text-danger underline-offset-2 hover:underline"
            >
              Reconnect
            </button>
          )}
        </span>
        {source.reason && <span className="truncate pl-6 text-[11px] text-danger">{source.reason}</span>}
      </div>
    );
  }

  const deleteButton = props.onDeleteConnection && source.connection_id && (
    <button
      type="button"
      aria-label={`Delete ${source.display_name}`}
      title={`Delete ${source.display_name}`}
      onClick={() => props.onDeleteConnection?.(source)}
      className={cn(HOVER_ACTION, "hover:bg-danger-soft hover:text-danger")}
    >
      <Trash2 className="h-3.5 w-3.5" />
    </button>
  );

  const resetButton = resettable && (
    <button
      type="button"
      title="Reset to the original data"
      disabled={resetting}
      onClick={() => setConfirming(true)}
      className="mr-1 flex h-6 shrink-0 items-center gap-1 rounded-md px-1.5 text-[11px] text-accent transition hover:bg-hover disabled:opacity-50"
    >
      <Undo className="h-3 w-3" />
      Reset
    </button>
  );
  const changesOnly = !resettable && source.source_type !== "demo" && (source.write_state?.changes ?? 0) > 0;
  const resetLine = (resettable || changesOnly) && (
    <ResetLine
      source={source}
      confirming={confirming}
      busy={resetting}
      onCancel={() => setConfirming(false)}
      onConfirm={() => void confirmReset()}
    />
  );

  if (chat && isCurrent) {
    return (
      <div data-source-id={source.id} data-this-chat="true" className="group rounded-r-[9px] shadow-[inset_2px_0_0_var(--accent)]">
        <div className="flex items-center gap-1">
        <span className={cn(ROW, "font-medium text-accent")}>
          <DialectIcon dialect={source.engine} decorative className="h-3.5 w-3.5 shrink-0" />
          <span className="truncate">{name}</span>
          <span className="ml-auto shrink-0">
            <ThisChatTag />
          </span>
        </span>
        {deleteButton}
        {resetButton}
        </div>
        {resetLine}
      </div>
    );
  }

  const selected = !chat && isCurrent;
  return (
    <div data-source-id={source.id} className={cn("group rounded-[9px]", selected ? "bg-accent-soft" : "hover:bg-hover")}>
      <div className="flex items-center gap-1">
      <button
        type="button"
        onClick={() => props.onSelect(source)}
        aria-current={selected ? "true" : undefined}
        title={chat ? `New chat with ${source.display_name}` : source.db_path ?? source.database ?? source.display_name}
        className={cn(ROW, "hover:bg-transparent", selected ? "font-medium text-accent" : "text-ink")}
      >
        <DialectIcon dialect={source.engine} decorative className="h-3.5 w-3.5 shrink-0" />
        <span className="truncate">{name}</span>
        {suggested && (
          <span className="ml-auto shrink-0 rounded-full bg-accent-soft px-1.5 py-px text-[10px] font-semibold text-accent">Suggested</span>
        )}
        {selected && <Check className="ml-auto h-3.5 w-3.5 shrink-0" />}
        {chat && !suggested && <NewChatHint />}
      </button>
      {deleteButton}
      {resetButton}
      </div>
      {resetLine}
    </div>
  );
}

function groupHint(group: DataSourceGroup) {
  if (group.id === "user_connection") {
    return { Icon: Lock, label: "read-only", title: "AurigaSQL only reads your connections. It never changes their data." };
  }
  if (group.sources.some((source) => source.write_state?.writable)) {
    return {
      Icon: Pencil,
      label: "editable",
      title: "AurigaSQL can change these demo databases after you approve. The original data is kept, so you can reset anytime.",
    };
  }
  return null;
}

function GroupHeader(props: {
  group: DataSourceGroup;
  open: boolean;
  filtering: boolean;
  onToggle: () => void;
  onDisconnect?: (groupId: DemoGroupId) => void;
}) {
  const { group } = props;
  const Chevron = props.open ? ChevronDown : ChevronRight;
  const count = props.filtering ? `${group.sources.length} of ${group.total}` : String(group.total);
  const hint = groupHint(group);
  const disconnectable = !!props.onDisconnect && isDemoGroupId(group.id);
  return (
    <div className="group mt-1 flex items-center gap-1 rounded-[9px] pr-1 hover:bg-hover">
      <button
        type="button"
        onClick={props.onToggle}
        aria-expanded={props.open}
        className="flex min-w-0 flex-1 items-center gap-1.5 px-2.5 pb-1 pt-2 text-left text-[11px] font-semibold text-muted"
      >
        <Chevron className="h-3 w-3 shrink-0" />
        <span className="truncate">{group.label}</span>
        <span className="font-normal text-faint">{count}</span>
      </button>
      {(hint || disconnectable) && (
        <span data-group-slot="true" className="mr-1.5 grid shrink-0 items-center justify-items-end">
          {hint && (
            <span
              title={hint.title}
              className={cn(
                "col-start-1 row-start-1 flex items-center gap-1 text-[11px] text-faint transition",
                disconnectable && "group-hover:opacity-0 group-has-[:focus-visible]:opacity-0",
              )}
            >
              <hint.Icon className="h-3 w-3" />
              {hint.label}
            </span>
          )}
          {disconnectable && (
            <button
              type="button"
              title={`Disconnect ${group.label}`}
              aria-label={`Disconnect ${group.label}`}
              onClick={() => props.onDisconnect?.(group.id as DemoGroupId)}
              className={cn(
                HOVER_ACTION,
                "pointer-events-none col-start-1 row-start-1 group-hover:pointer-events-auto group-has-[:focus-visible]:pointer-events-auto group-has-[:focus-visible]:opacity-100",
              )}
            >
              <Unplug className="h-3 w-3" />
              Disconnect
            </button>
          )}
        </span>
      )}
    </div>
  );
}

function EmptyState(props: { icon: ReactNode; title: string; body?: string; children?: ReactNode }) {
  return (
    <div className="mx-1 mt-2 flex flex-col items-center rounded-2xl px-3 py-3 text-center text-[12.5px] leading-5 text-muted">
      <div className="mb-2.5 flex h-9 w-9 items-center justify-center rounded-[10px] bg-accent-soft text-accent">{props.icon}</div>
      <div className="text-[13.5px] font-medium text-ink">{props.title}</div>
      {props.body && <div className="mt-1">{props.body}</div>}
      {props.children}
    </div>
  );
}

export function DataListView(props: DataListProps & ViewState) {
  const openSettings = useOpenSettings();
  const groups = useMemo(() => groupDataSources(props.sources), [props.sources]);
  const filtering = props.query.trim() !== "";
  const visibleGroups = filtering ? filterDataSourceGroups(groups, props.query) : groups;
  const hasReady = props.sources.some((source) => source.ready);
  const openConnections = openSettings ? () => openSettings("connections") : null;

  if (props.sources.length === 0) {
    // Its own scroll box: in a short sidebar the buttons must not spill over what follows.
    return (
      <div className="min-h-0 flex-1 overflow-y-auto">
      <EmptyState
        icon={<Database className="h-4 w-4" />}
        title="No data connected yet"
        body="Connect PostgreSQL, MySQL, DuckDB or SQLite, or try the demo databases."
      >
        {openConnections && (
          <>
            <button
              type="button"
              onClick={openConnections}
              className="mt-3.5 w-full rounded-[10px] bg-accent py-2 text-[13px] font-medium text-accent-ink transition hover:opacity-90"
            >
              Connect a database
            </button>
            <button
              type="button"
              onClick={openConnections}
              className="mt-2 w-full rounded-[10px] border border-line bg-card py-[7px] text-[13px] text-ink transition hover:bg-hover"
            >
              Use demo data
            </button>
          </>
        )}
      </EmptyState>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {props.showFilter !== false && (
      <label className="mx-0.5 mb-1.5 flex items-center gap-2 rounded-[10px] border border-line bg-card px-2.5 py-[7px] text-[13px] text-muted focus-within:border-accent/50">
        <Search className="h-3.5 w-3.5 shrink-0" />
        <input
          value={props.query}
          onChange={(event) => props.onQueryChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape") props.onQueryChange("");
          }}
          placeholder="Filter data sources"
          aria-label="Filter data sources"
          ref={props.filterInputRef}
          className="min-w-0 flex-1 border-0 bg-transparent text-ink placeholder:text-faint focus:outline-none"
        />
        {filtering && (
          <button type="button" aria-label="Clear filter" onClick={() => props.onQueryChange("")} className="shrink-0 rounded text-faint hover:text-ink">
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </label>
      )}

      <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
        {!filtering && hasReady && <AutoRow {...props} />}
        {filtering && visibleGroups.length === 0 && (
          <EmptyState icon={<Search className="h-4 w-4" />} title={`No data sources match "${props.query.trim()}"`} body="Check the name, or add a new connection.">
            <button
              type="button"
              onClick={() => props.onQueryChange("")}
              className="mt-3 rounded-full border border-accent bg-card px-3 py-1 text-[12.5px] text-accent transition hover:bg-accent-soft"
            >
              Clear filter
            </button>
          </EmptyState>
        )}
        {visibleGroups.map((group) => {
          const open = filtering || (props.openGroups[group.id] ?? !group.demo);
          const showAll = filtering || props.expandedGroups[group.id];
          // Sources that need attention (failed connections) are never tucked behind "Show N more".
          const ready = group.sources.filter((source) => source.ready);
          const unready = group.sources.filter((source) => !source.ready);
          const shown = showAll ? [...ready, ...unready] : [...ready.slice(0, GROUP_PREVIEW_COUNT), ...unready];
          const hidden = group.sources.length - shown.length;
          return (
            <div key={group.id}>
              <GroupHeader
                group={group}
                open={open}
                filtering={filtering}
                onToggle={() => props.onToggleGroup(group.id)}
                onDisconnect={props.onDisconnectDemoGroup}
              />
              {open && (
                <>
                  {shown.map((source) => (
                    <SourceRow key={source.id} {...props} source={source} query={props.query} />
                  ))}
                  {hidden > 0 && (
                    <button
                      type="button"
                      onClick={() => props.onShowMore(group.id)}
                      className="w-full rounded-[9px] py-1.5 pl-8 text-left text-[12px] text-accent hover:bg-hover"
                    >
                      Show {hidden} more
                    </button>
                  )}
                </>
              )}
            </div>
          );
        })}
      </div>

    </div>
  );
}

/** The Data tab: filter, groups and "Show N more" are local; selection comes from the page. */
export function SidebarDataList(props: DataListProps) {
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement>(null);

  const filterInputRef = useRef<HTMLInputElement>(null);
  const lastShowFilterRef = useRef(props.showFilter);

  // Hiding the filter clears it, so a forgotten query never hides sources. Showing it focuses the
  // field, but only when the user just turned it on, not when the list remounts with it already on.
  useEffect(() => {
    if (props.showFilter === false) setQuery("");
    else if (lastShowFilterRef.current === false) filterInputRef.current?.focus();
    lastShowFilterRef.current = props.showFilter;
  }, [props.showFilter]);

  useEffect(() => {
    if (props.scrollToSelectedToken === undefined) return;
    const frame = revealRow(props.selectedSourceId, '[aria-current="true"], [data-this-chat="true"]');
    return () => window.cancelAnimationFrame(frame);
  }, [props.scrollToSelectedToken]);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({});
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});

  // Open whatever hides a row (a folded group, "Show N more"), then scroll it into view.
  function revealRow(sourceId: string | null, selector: string) {
    const target = revealTargetFor(props.sources, sourceId);
    if (target) {
      setOpenGroups((current) => ({ ...current, [target.groupId]: true }));
      if (target.expand) setExpandedGroups((current) => ({ ...current, [target.groupId]: true }));
    }
    return window.requestAnimationFrame(() => {
      rootRef.current?.querySelector(selector)?.scrollIntoView({ block: "nearest" });
    });
  }

  useEffect(() => {
    const id = props.suggestedSourceId;
    if (!id) return;
    const frame = revealRow(id, `[data-source-id="${CSS.escape(id)}"]`);
    return () => window.cancelAnimationFrame(frame);
  }, [props.suggestedSourceId, props.sources]);

  return (
    <div ref={rootRef} className="flex min-h-0 flex-1 flex-col">
    <DataListView
      {...props}
      query={query}
      filterInputRef={filterInputRef}
      openGroups={openGroups}
      expandedGroups={expandedGroups}
      onQueryChange={setQuery}
      onToggleGroup={(groupId) =>
        setOpenGroups((current) => {
          const group = groupDataSources(props.sources).find((candidate) => candidate.id === groupId);
          const wasOpen = current[groupId] ?? !group?.demo;
          return { ...current, [groupId]: !wasOpen };
        })
      }
      onShowMore={(groupId) => setExpandedGroups((current) => ({ ...current, [groupId]: true }))}
    />
    </div>
  );
}
