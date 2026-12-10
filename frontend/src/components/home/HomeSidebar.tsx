import { useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { ChevronDown, ChevronRight, Database, MessageCircle, PanelLeft, PanelLeftClose, Plus, Search, Settings2, Sparkles, SquarePen, X } from "lucide-react";
import type { DataSource, DemoGroupId } from "../../api/bff";
import type { Conversation } from "../../state/types";
import { buildHistoryItems } from "../../lib/conversationHistory";
import { useResizable } from "../../lib/useResizable";
import { ResizeHandle } from "../ResizeHandle";
import { cn } from "../../lib/cn";
import { useAccount } from "../../state/accountContext";
import { UserMenu } from "../account/UserMenu";
import { useOpenSettings } from "../../state/settingsContext";
import { SidebarWidthContext } from "../../state/sidebarWidthContext";
import {
  dataSectionCollapsed,
  DEFAULT_DATA_SPLIT,
  dragDataSection,
  halfViewportSplit,
  isDataSectionOpen,
  setDataSplit,
  setHeldDataSplit,
  useDataRevealCount,
  useDataSplit,
  useHeldDataSplit,
} from "../../lib/sidebarLayout";
import { DialectIcon } from "./DialectIcon";
import { SidebarDataList, type DataListMode } from "./SidebarDataList";
import { SidebarRecents } from "./SidebarRecents";
import { DEFAULT_SIDEBAR_WIDTH, MAX_SIDEBAR_WIDTH, MIN_SIDEBAR_WIDTH } from "../../lib/sidebarWidth";

const SIDEBAR_BG = "app-shell-bg";
type SidebarSection = "chat" | "workspace";
const SECTION_LABEL = "text-[10.5px] font-semibold uppercase tracking-[0.14em] text-muted";
const ICON_BUTTON = "flex h-6 w-6 items-center justify-center rounded-md text-muted transition-colors hover:bg-hover hover:text-ink";
const RAIL_BUTTON = "flex h-9 w-9 items-center justify-center rounded-lg text-muted transition-colors hover:bg-hover hover:text-ink";

// The divider's line is 10 px above the Data source section: half its h-3 plus its my-1.
const DIVIDER_LINE_ABOVE = 10;

export function HomeSidebar(props: {
  conversations: Conversation[];
  onNewFlow: () => void;
  onOpen: (id: string) => void;
  onDeleteConversation?: (id: string) => void;
  activeSection?: SidebarSection;
  activeConversationId?: string | null;
  /** Leave out to show Recents only, without the Data source section. */
  dataSources?: DataSource[];
  dataSourceMode?: DataListMode;
  selectedDataSourceId?: string | null;
  /** Shown when the selected source is no longer in the list (e.g. a chat whose source was deleted). */
  selectedDataSourceName?: string | null;
  suggestedDataSourceId?: string | null;
  onSelectDataSource?: (source: DataSource) => void;
  onSelectAutoDataSource?: () => void;
  onDeleteDataSource?: (source: DataSource) => void;
  onDisconnectDemoGroup?: (groupId: DemoGroupId) => void;
  onResetSource?: (source: DataSource) => Promise<void>;
  onOpenLlmConfig?: () => void;
}) {
  const openSettings = useOpenSettings();
  const account = useAccount();
  const sidebarState = useContext(SidebarWidthContext);
  const [collapsed, setCollapsed] = useState(false);
  const { width, dragging, onPointerDown } = useResizable({
    initial: sidebarState?.width ?? DEFAULT_SIDEBAR_WIDTH,
    min: MIN_SIDEBAR_WIDTH,
    max: MAX_SIDEBAR_WIDTH,
    edge: "right",
    onResizeEnd: (width) => sidebarState?.dispatch({ type: "SET_SIDEBAR_WIDTH", width }),
  });
  const recentItems = useMemo(() => buildHistoryItems(props.conversations), [props.conversations]);
  const [chatQuery, setChatQuery] = useState("");
  const [filterOpen, setFilterOpen] = useState(false);

  const hasData = props.dataSources !== undefined;
  const sources = props.dataSources ?? [];
  // A suggestion lives in the list, so it opens a collapsed section without changing the saved choice;
  // closing the section during that suggestion keeps it closed.
  const [dismissedSuggestion, setDismissedSuggestion] = useState<string | null>(null);
  const dataOpen = isDataSectionOpen(dataSectionCollapsed.use(), props.suggestedDataSourceId, dismissedSuggestion);
  // On load the section fits its rows, capped by the saved split. Dragged (or moved by keys), it
  // takes that height and keeps it until a reload or a double-click, even over a short list;
  // dragged down past its header, it collapses.
  const storedSplit = useDataSplit();
  const heldSplit = useHeldDataSplit();
  const [drag, setDrag] = useState<{ split: number; collapse: boolean } | null>(null);
  const sizedSplit = drag?.split ?? heldSplit;
  const draggingRef = useRef(false);
  const splitAreaRef = useRef<HTMLDivElement>(null);
  const dataSectionRef = useRef<HTMLElement>(null);
  const dataHeaderRef = useRef<HTMLDivElement>(null);
  // The divider never rises above the middle of the window; re-measured as the window changes.
  const [maxSplit, setMaxSplit] = useState(1);
  const split = Math.min(sizedSplit ?? storedSplit, maxSplit);

  // The composer's source pill asks to show the data sources: expand and scroll to the pick.
  const revealCount = useDataRevealCount();
  const lastRevealRef = useRef(revealCount);
  const [scrollToken, setScrollToken] = useState<number | undefined>(undefined);
  useEffect(() => {
    if (revealCount === lastRevealRef.current) return;
    lastRevealRef.current = revealCount;
    setCollapsed(false);
    setScrollToken(revealCount);
  }, [revealCount]);

  const picked = sources.find((source) => source.id === props.selectedDataSourceId) ?? null;
  // With nothing connected the section is a short "connect data" guide: no cap, nothing to resize.
  // With sources the divider stays even while the section is collapsed: pulling it up opens it.
  const draggable = sources.length > 0;
  const resizable = dataOpen && draggable;

  // A closed section takes its filter with it, so reopening never jumps focus into the field.
  useEffect(() => {
    if (!dataOpen) setFilterOpen(false);
  }, [dataOpen]);
  // If the divider disappears mid-drag, end the drag rather than leave it stuck to the pointer.
  useEffect(() => {
    if (draggable) return;
    draggingRef.current = false;
    setDrag(null);
  }, [draggable]);

  useLayoutEffect(() => {
    const area = splitAreaRef.current;
    if (!area) return;
    const update = () => {
      const rect = area.getBoundingClientRect();
      setMaxSplit(halfViewportSplit(rect.bottom, rect.height, window.innerHeight, DIVIDER_LINE_ABOVE));
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(area);
    window.addEventListener("resize", update);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", update);
    };
  }, [collapsed]);

  function collapseDataSection() {
    dataSectionCollapsed.set("collapsed");
    setDismissedSuggestion(props.suggestedDataSourceId ?? null);
    // Reopened, it fits its rows again.
    setHeldDataSplit(null);
  }

  function toggleDataSection() {
    if (dataOpen) collapseDataSection();
    else dataSectionCollapsed.set("open");
  }

  /** Where the open section would end up at this height (px). */
  function dragTo(sectionPx: number) {
    const area = splitAreaRef.current?.getBoundingClientRect();
    if (!area || area.height <= 0) return null;
    return dragDataSection(sectionPx, dataHeaderRef.current?.offsetHeight ?? 0, area.height, maxSplit);
  }

  /** The section's height as the divider's line sits at this y. */
  function sectionPxAt(clientY: number): number {
    const area = splitAreaRef.current?.getBoundingClientRect();
    return area ? area.bottom - clientY - DIVIDER_LINE_ABOVE : 0;
  }

  function settleDrag(next: { split: number; collapse: boolean }) {
    if (next.collapse) collapseDataSection();
    else resizeDataSection(next.split);
  }

  /** Hold this height now; save it as the cap the rows fit under after a reload. */
  function resizeDataSection(value: number) {
    if (!dataOpen) dataSectionCollapsed.set("open");
    setHeldDataSplit(value);
    setDataSplit(value);
  }

  function resetDataSection() {
    if (!dataOpen) dataSectionCollapsed.set("open");
    setHeldDataSplit(null);
    setDataSplit(DEFAULT_DATA_SPLIT);
  }

  function onDividerPointerDown(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return; // a right-click opens a menu that swallows the pointerup
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    draggingRef.current = true;
  }

  function onDividerPointerMove(event: PointerEvent<HTMLDivElement>) {
    if (!draggingRef.current) return;
    const next = dragTo(sectionPxAt(event.clientY));
    if (!next) return;
    // Pulled up from collapsed past its header, the section opens and follows the pointer;
    // pushed back down it shows its header alone and collapses again on release.
    if (!dataOpen && !next.collapse) dataSectionCollapsed.set("open");
    setDrag(next);
  }

  function onDividerPointerUp() {
    if (!draggingRef.current) return;
    draggingRef.current = false;
    // A click without a drag changes nothing.
    if (drag) settleDrag(drag);
    setDrag(null);
  }

  function onDividerKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const step = event.key === "ArrowUp" ? 1 : event.key === "ArrowDown" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    // From the height shown, which may be the rows' fit rather than the saved split.
    const area = splitAreaRef.current?.getBoundingClientRect();
    const shownPx = dataSectionRef.current?.getBoundingClientRect().height ?? 0;
    const next = area ? dragTo(shownPx + step * 0.05 * area.height) : null;
    if (next) settleDrag(next);
  }

  if (collapsed) {
    return (
      <aside
        className={`flex w-14 shrink-0 flex-col items-center gap-3 border-r border-line/80 ${SIDEBAR_BG} px-2 py-4`}
      >
        <button onClick={() => setCollapsed(false)} title="Expand sidebar" aria-label="Expand sidebar" className={RAIL_BUTTON}>
          <PanelLeft className="h-5 w-5" />
        </button>
        <button
          onClick={props.onNewFlow}
          title="New chat"
          aria-label="New chat"
          className={cn(
            "flex h-9 w-9 items-center justify-center rounded-lg transition-colors",
            props.activeSection === "chat" ? "bg-accent-soft text-accent" : "text-muted hover:bg-hover hover:text-ink",
          )}
        >
          <SquarePen className="h-4 w-4" />
        </button>
        <button onClick={() => setCollapsed(false)} title="Recents" aria-label="Recents" className={RAIL_BUTTON}>
          <MessageCircle className="h-4 w-4" />
        </button>
        {hasData && (
          <button
            onClick={() => {
              dataSectionCollapsed.set("open");
              setCollapsed(false);
            }}
            title="Data"
            aria-label="Data"
            className={RAIL_BUTTON}
          >
            <Database className="h-4 w-4" />
          </button>
        )}
        <button
          onClick={openSettings ? () => openSettings() : props.onOpenLlmConfig}
          title="Settings"
          aria-label="Settings"
          className={cn(RAIL_BUTTON, account && "mt-auto")}
        >
          <Settings2 className="h-4 w-4" />
        </button>
        {account && <UserMenu variant="avatar" className="h-9 w-9" />}
      </aside>
    );
  }

  return (
    <aside
      style={{ width }}
      className={`relative flex shrink-0 flex-col border-r border-line/80 ${SIDEBAR_BG} px-4 py-4`}
    >
      {/* Brand + collapse */}
      <div className="mb-4 flex items-center justify-between px-2">
        <button
          onClick={props.onNewFlow}
          title="Start a new conversation"
          className="rounded-md text-[24px] font-semibold tracking-tight transition-opacity hover:opacity-75"
        >
          <span className="text-accent">Auriga</span>
          <span className="font-semibold text-ink">SQL</span>
        </button>
        <button
          onClick={() => setCollapsed(true)}
          title="Collapse sidebar"
          aria-label="Collapse sidebar"
          className="flex h-8 w-8 items-center justify-center rounded-lg text-muted transition-colors hover:bg-hover hover:text-ink"
        >
          <PanelLeftClose className="h-[18px] w-[18px]" />
        </button>
      </div>

      <div className="mb-4">
        <button
          onClick={props.onNewFlow}
          className={cn(
            "flex w-full items-center gap-2 rounded-xl px-3 py-3 text-[15px] transition-colors",
            props.activeSection === "chat"
              ? "bg-accent-soft text-accent"
              : "text-muted hover:bg-hover hover:text-ink",
          )}
        >
          <SquarePen className="h-[17px] w-[17px]" />
          New chat
        </button>
      </div>

      <div ref={splitAreaRef} className="flex min-h-0 flex-1 flex-col">
        {/* Recents: every chat, searchable, grouped by day */}
        <section aria-label="Recents" className="flex min-h-[5.5rem] flex-1 flex-col overflow-hidden">
          <div className="flex items-center gap-1.5 px-2 pb-1.5">
            <h2 className={SECTION_LABEL}>Recents</h2>
            <span className="text-[11px] text-faint">{recentItems.length}</span>
          </div>
          {recentItems.length > 0 && (
            <label className="mx-0.5 mb-1 flex items-center gap-2 rounded-[10px] border border-line bg-card px-2.5 py-1.5 text-[13px] text-muted focus-within:border-accent/50">
              <Search className="h-3.5 w-3.5 shrink-0" />
              <input
                value={chatQuery}
                onChange={(event) => setChatQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Escape") setChatQuery("");
                }}
                placeholder="Search chats"
                aria-label="Search chats"
                className="min-w-0 flex-1 border-0 bg-transparent text-ink placeholder:text-faint focus:outline-none"
              />
              {chatQuery && (
                <button type="button" aria-label="Clear search" onClick={() => setChatQuery("")} className="shrink-0 rounded text-faint hover:text-ink">
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </label>
          )}
          <div className="min-h-0 flex-1 overflow-y-auto">
            <SidebarRecents
              items={recentItems}
              query={chatQuery}
              activeConversationId={props.activeConversationId}
              onOpen={props.onOpen}
              onDeleteConversation={props.onDeleteConversation}
            />
          </div>
        </section>

        {hasData && (
          <>
            {draggable ? (
              <div
                role="separator"
                aria-orientation="horizontal"
                aria-label="Resize data source section"
                aria-valuemin={0}
                aria-valuemax={Math.round(Math.min(maxSplit, 0.85) * 100)}
                aria-valuenow={Math.round(split * 100)}
                tabIndex={0}
                title="Drag to resize · double-click to fit the list"
                onPointerDown={onDividerPointerDown}
                onPointerMove={onDividerPointerMove}
                onPointerUp={onDividerPointerUp}
                onPointerCancel={onDividerPointerUp}
                onLostPointerCapture={onDividerPointerUp}
                onDoubleClick={resetDataSection}
                onKeyDown={onDividerKeyDown}
                className="group relative my-1 flex h-3 shrink-0 cursor-row-resize touch-none items-center justify-center focus-visible:outline-none"
              >
                <span className="absolute inset-x-0 top-1/2 border-t border-line" />
                <span className="relative h-1 w-7 rounded-full bg-line transition-colors group-hover:bg-faint group-focus-visible:bg-accent" />
              </div>
            ) : (
              <div className="my-1.5 shrink-0 border-t border-line" />
            )}

            {/* Data source: the full picker, also where sources are managed */}
            <section
              ref={dataSectionRef}
              aria-label="Data source"
              // Open, it fits its rows up to the split (a long list scrolls) until the divider is moved;
              // then the split is its height. It shrinks before Recents' header and search would be
              // covered (Recents keeps a minimum height).
              className={cn("flex min-h-0 flex-col overflow-hidden", dataOpen ? "flex-initial" : "shrink-0")}
              style={!resizable ? undefined : sizedSplit !== null ? { height: `${split * 100}%` } : { maxHeight: `${split * 100}%` }}
            >
              <div ref={dataHeaderRef} className="flex shrink-0 items-center gap-1 pb-1 pl-1 pr-0.5">
                <h2 className="flex min-w-0 flex-1">
                <button
                  type="button"
                  aria-expanded={dataOpen}
                  onClick={toggleDataSection}
                  className="flex min-w-0 flex-1 items-center gap-1.5 rounded-md px-1 py-0.5 text-left hover:bg-hover"
                >
                  {dataOpen ? <ChevronDown className="h-3 w-3 shrink-0 text-muted" /> : <ChevronRight className="h-3 w-3 shrink-0 text-muted" />}
                  <span className={SECTION_LABEL}>Data source</span>
                  <span className="text-[11px] text-faint">{sources.length}</span>
                  {!dataOpen && (
                    <span className="ml-1 flex min-w-0 items-center gap-1 text-[12px] font-medium text-accent">
                      {picked ? (
                        <>
                          <DialectIcon dialect={picked.engine} decorative className="h-3 w-3 shrink-0" />
                          <span className="truncate">{picked.display_name}</span>
                        </>
                      ) : props.selectedDataSourceId ? (
                        // Picked but no longer listed (e.g. deleted): name it, never claim Auto.
                        props.selectedDataSourceName ? <span className="truncate">{props.selectedDataSourceName}</span> : null
                      ) : (
                        <>
                          <Sparkles className="h-3 w-3 shrink-0" />
                          <span>Auto</span>
                        </>
                      )}
                    </span>
                  )}
                </button>
                </h2>
                {dataOpen && sources.length > 0 && (
                  <button
                    type="button"
                    aria-label={filterOpen ? "Hide filter" : "Show filter"}
                    aria-pressed={filterOpen}
                    title={filterOpen ? "Hide filter" : "Show filter"}
                    onClick={() => setFilterOpen((open) => !open)}
                    className={cn(ICON_BUTTON, filterOpen && "bg-accent-soft text-accent")}
                  >
                    <Search className="h-3.5 w-3.5" />
                  </button>
                )}
                {openSettings && (
                  <button
                    type="button"
                    aria-label="Add connection"
                    title="Add connection"
                    onClick={() => openSettings("connections")}
                    className={cn(ICON_BUTTON, "text-accent")}
                  >
                    <Plus className="h-4 w-4" />
                  </button>
                )}
              </div>
              {dataOpen && (
                <SidebarDataList
                  sources={sources}
                  mode={props.dataSourceMode ?? "home"}
                  selectedSourceId={props.selectedDataSourceId ?? null}
                  suggestedSourceId={props.suggestedDataSourceId}
                  onSelect={(source) => props.onSelectDataSource?.(source)}
                  onSelectAuto={() => props.onSelectAutoDataSource?.()}
                  onDeleteConnection={props.onDeleteDataSource}
                  onDisconnectDemoGroup={props.onDisconnectDemoGroup}
                  onResetSource={props.onResetSource}
                  showFilter={filterOpen}
                  scrollToSelectedToken={scrollToken}
                />
              )}
            </section>
          </>
        )}
      </div>

      {account ? (
        <div className="relative mt-3 flex items-center gap-1 border-t border-line px-1 pt-2">
          <UserMenu variant="row" className="flex-1" />
          <button
            type="button"
            onClick={openSettings ? () => openSettings() : props.onOpenLlmConfig}
            title="Settings"
            aria-label="Settings"
            className={cn(RAIL_BUTTON, "shrink-0")}
          >
            <Settings2 className="h-4 w-4" />
          </button>
        </div>
      ) : (
        <div className="mt-3 border-t border-line px-2 pt-2">
          <button
            type="button"
            onClick={openSettings ? () => openSettings() : props.onOpenLlmConfig}
            className="flex w-full items-center gap-2 rounded-xl px-2 py-1 text-left transition hover:bg-hover"
          >
            <div className="flex h-6 w-6 items-center justify-center rounded-full bg-accent-soft text-accent">
              <Settings2 className="h-3.5 w-3.5" />
            </div>
            <span className="flex-1 text-[14px] text-ink">Settings</span>
          </button>
        </div>
      )}

      <ResizeHandle edge="right" dragging={dragging} onPointerDown={onPointerDown} />
    </aside>
  );
}
