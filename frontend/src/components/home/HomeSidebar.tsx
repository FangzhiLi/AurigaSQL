import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { Database, Loader2, MessageCircle, PanelLeft, PanelLeftClose, Settings2, SquarePen, Trash2 } from "lucide-react";
import type { DataSource, DemoGroupId } from "../../api/bff";
import type { Conversation } from "../../state/types";
import { buildHistoryItems } from "../../lib/conversationHistory";
import { DialectIcon } from "./DialectIcon";
import { HistoryAvatar } from "./HistoryAvatar";
import { useResizable } from "../../lib/useResizable";
import { ResizeHandle } from "../ResizeHandle";
import { cn } from "../../lib/cn";
import { useOpenSettings } from "../../state/settingsContext";
import { inferDataEngine } from "../../lib/databaseEngine";
import { SidebarWidthContext } from "../../state/sidebarWidthContext";
import { setSidebarTab, useSidebarRevealCount, useSidebarTab, type SidebarTab } from "../../lib/sidebarTab";
import { SidebarDataList, type DataListMode } from "./SidebarDataList";
import { DEFAULT_SIDEBAR_WIDTH, MAX_SIDEBAR_WIDTH, MIN_SIDEBAR_WIDTH } from "../../lib/sidebarWidth";

const SIDEBAR_BG = "app-shell-bg";
type SidebarSection = "chat" | "workspace";

function HistoryTitle({ title, selected, running }: { title: string; selected: boolean; running: boolean }) {
  return (
    <span className="flex items-center gap-2">
      {running && (
        <span className="shrink-0 text-accent" title="Working">
          <Loader2 aria-hidden="true" className="h-3.5 w-3.5 motion-safe:animate-spin" />
          <span className="sr-only">Working</span>
        </span>
      )}
      <span className={cn("min-w-0 flex-1 truncate text-[14.5px]", selected ? "text-accent" : "text-ink")}>
        {title}
      </span>
    </span>
  );
}

export function HomeSidebar(props: {
  conversations: Conversation[];
  onNewFlow: () => void;
  onOpen: (id: string) => void;
  onDeleteConversation?: (id: string) => void;
  activeSection?: SidebarSection;
  activeConversationId?: string | null;
  /** Leave out to show History only, without the Chats / Data tabs. */
  dataSources?: DataSource[];
  dataSourceMode?: DataListMode;
  selectedDataSourceId?: string | null;
  suggestedDataSourceId?: string | null;
  onSelectDataSource?: (source: DataSource) => void;
  onSelectAutoDataSource?: () => void;
  onDeleteDataSource?: (source: DataSource) => void;
  onDisconnectDemoGroup?: (groupId: DemoGroupId) => void;
  onOpenLlmConfig?: () => void;
}) {
  const openSettings = useOpenSettings();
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
  const showTabs = props.dataSources !== undefined;
  const storedTab = useSidebarTab();
  const tab: SidebarTab = showTabs ? storedTab : "chats";
  const revealCount = useSidebarRevealCount();
  const lastRevealRef = useRef(revealCount);
  useEffect(() => {
    // Someone asked to show a tab (e.g. the composer's source pill): open the sidebar.
    if (revealCount === lastRevealRef.current) return;
    lastRevealRef.current = revealCount;
    setCollapsed(false);
  }, [revealCount]);

  function openTab(next: SidebarTab) {
    setSidebarTab(next);
    setCollapsed(false);
  }

  if (collapsed) {
    return (
      <aside
        className={`flex w-14 shrink-0 flex-col items-center gap-3 border-r border-line/80 ${SIDEBAR_BG} px-2 py-4`}
      >
        <button
          onClick={() => setCollapsed(false)}
          title="Expand sidebar"
          aria-label="Expand sidebar"
          className="flex h-9 w-9 items-center justify-center rounded-lg text-muted transition-colors hover:bg-hover hover:text-ink"
        >
          <PanelLeft className="h-5 w-5" />
        </button>
        <button
          onClick={props.onNewFlow}
          title="New chat"
          aria-label="New chat"
          className={cn(
            "flex h-9 w-9 items-center justify-center rounded-lg transition-colors",
            props.activeSection === "chat"
              ? "bg-accent-soft text-accent"
              : "text-muted hover:bg-hover hover:text-ink",
          )}
        >
          <SquarePen className="h-4 w-4" />
        </button>
        {showTabs && (
          <>
            <button
              onClick={() => openTab("chats")}
              title="Chats"
              aria-label="Chats"
              className="flex h-9 w-9 items-center justify-center rounded-lg text-muted transition-colors hover:bg-hover hover:text-ink"
            >
              <MessageCircle className="h-4 w-4" />
            </button>
            <button
              onClick={() => openTab("data")}
              title="Data"
              aria-label="Data"
              className="flex h-9 w-9 items-center justify-center rounded-lg text-muted transition-colors hover:bg-hover hover:text-ink"
            >
              <Database className="h-4 w-4" />
            </button>
          </>
        )}
        <button
          onClick={openSettings ? () => openSettings() : props.onOpenLlmConfig}
          title="Settings"
          aria-label="Settings"
          className="flex h-9 w-9 items-center justify-center rounded-lg text-muted transition-colors hover:bg-hover hover:text-ink"
        >
          <Settings2 className="h-4 w-4" />
        </button>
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

      <div className="mb-5">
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

      {showTabs && (
        <div role="tablist" aria-label="Sidebar" className="mx-0.5 mb-3 flex gap-0.5 rounded-[11px] bg-hover p-[3px]">
          {([
            ["chats", "Chats", MessageCircle, recentItems.length],
            ["data", "Data", Database, props.dataSources?.length ?? 0],
          ] as const).map(([id, label, Icon, count]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              onClick={() => setSidebarTab(id)}
              className={cn(
                "flex flex-1 items-center justify-center gap-1.5 rounded-[9px] py-1.5 text-[13px] transition-colors",
                tab === id ? "bg-card font-medium text-ink shadow-sm" : "text-muted hover:text-ink",
              )}
            >
              <Icon className="h-3.5 w-3.5" />
              {label}<span className="text-[11px] font-normal text-faint">{count}</span>
            </button>
          ))}
        </div>
      )}

      {tab === "data" ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <SidebarDataList
            sources={props.dataSources ?? []}
            mode={props.dataSourceMode ?? "home"}
            selectedSourceId={props.selectedDataSourceId ?? null}
            suggestedSourceId={props.suggestedDataSourceId}
            onSelect={(source) => props.onSelectDataSource?.(source)}
            onSelectAuto={() => props.onSelectAutoDataSource?.()}
            onDeleteConnection={props.onDeleteDataSource}
            onDisconnectDemoGroup={props.onDisconnectDemoGroup}
          />
        </div>
      ) : (
      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mb-2 px-2 text-[16px] font-semibold text-muted">History</div>
        {recentItems.length === 0 && (
          <p className="px-2 text-[12px] text-faint">No conversations yet.</p>
        )}
        {recentItems.map((item) => {
          const c = item.primary;
          const selected = item.conversations.some((conversation) => conversation.id === props.activeConversationId);
          const running = item.conversations.some(({ status }) => status === "starting" || status === "active");
          return (
            <div
              key={item.key}
              className={cn(
                "group flex items-center gap-2 rounded-xl px-3 py-2.5 transition-colors",
                selected ? "bg-accent-soft" : "hover:bg-hover",
              )}
            >
              <button
                aria-current={selected ? "true" : undefined}
                onClick={() => props.onOpen(item.latest.id)}
                className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
              >
                <HistoryAvatar seed={item.key} index={c.historyAvatar} shapes={c.historyAvatarShapes} variant={c.historyAvatarVariant} className="h-8 w-8 shrink-0 text-muted" />
                <span className="block min-w-0 flex-1">
                  <HistoryTitle title={c.summary ?? c.title} selected={selected} running={running} />
                  <span className={cn("mt-1 flex items-center gap-1.5 text-[12px]", selected ? "text-accent/75" : "text-faint")}>
                    <DialectIcon dialect={c.source?.engine ?? inferDataEngine(c.database)} className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">
                      {c.database || (c.status === "error" ? "Could not start" : "Choosing a database…")}
                      {c.databases.length > 1 ? ` +${c.databases.length - 1}` : ""}
                    </span>
                  </span>
                </span>
              </button>
              {props.onDeleteConversation && (
                <button
                  type="button"
                  aria-label="Delete conversation"
                  title="Delete conversation"
                  onClick={(event) => {
                    event.stopPropagation();
                    item.conversations.forEach((conversation) => props.onDeleteConversation?.(conversation.id));
                  }}
                  className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-faint opacity-0 transition hover:bg-danger-soft hover:text-danger group-hover:opacity-100"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          );
        })}
      </div>
      )}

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

      <ResizeHandle edge="right" dragging={dragging} onPointerDown={onPointerDown} />
    </aside>
  );
}
