import { Loader2, Trash2 } from "lucide-react";
import type { HistoryItem } from "../../lib/conversationHistory";
import { cn } from "../../lib/cn";
import { inferDataEngine } from "../../lib/databaseEngine";
import { filterHistoryItems, groupHistoryByTime } from "../../lib/historyGroups";
import { DialectIcon } from "./DialectIcon";
import { HistoryAvatar } from "./HistoryAvatar";
import { Highlighted } from "./SidebarDataList";

function HistoryTitle({ title, query, selected, running }: { title: string; query: string; selected: boolean; running: boolean }) {
  return (
    <span className="flex items-center gap-2">
      {running && (
        <span className="shrink-0 text-accent" title="Working">
          <Loader2 aria-hidden="true" className="h-3.5 w-3.5 motion-safe:animate-spin" />
          <span className="sr-only">Working</span>
        </span>
      )}
      <span className={cn("min-w-0 flex-1 truncate text-[14px]", selected ? "text-accent" : "text-ink")}>
        <Highlighted text={title} query={query} />
      </span>
    </span>
  );
}

/** Recent chats, filtered by the search box and grouped by the day of their latest activity. */
export function SidebarRecents(props: {
  items: HistoryItem[];
  query: string;
  activeConversationId?: string | null;
  onOpen: (id: string) => void;
  onDeleteConversation?: (id: string) => void;
}) {
  if (props.items.length === 0) {
    return <p className="px-2 text-[12px] text-faint">No conversations yet.</p>;
  }
  const groups = groupHistoryByTime(filterHistoryItems(props.items, props.query), Date.now());
  if (groups.length === 0) {
    return <p className="px-2 py-2 text-[12px] text-faint">{`No chats match "${props.query.trim()}"`}</p>;
  }
  return (
    <>
      {groups.map((group) => (
        <section key={group.label} aria-label={group.label}>
          <div className="px-2 pb-1 pt-2.5 text-[10.5px] font-semibold tracking-[0.04em] text-faint">{group.label}</div>
          {group.items.map((item) => {
            const c = item.primary;
            const selected = item.conversations.some((conversation) => conversation.id === props.activeConversationId);
            const running = item.conversations.some(({ status }) => status === "starting" || status === "active");
            return (
              <div
                key={item.key}
                className={cn("group flex items-center gap-2 rounded-xl px-2.5 py-2 transition-colors", selected ? "bg-accent-soft" : "hover:bg-hover")}
              >
                <button
                  aria-current={selected ? "true" : undefined}
                  onClick={() => props.onOpen(item.latest.id)}
                  className="flex min-w-0 flex-1 items-center gap-2.5 text-left"
                >
                  <HistoryAvatar seed={item.key} index={c.historyAvatar} shapes={c.historyAvatarShapes} variant={c.historyAvatarVariant} className="h-8 w-8 shrink-0 text-muted" />
                  <span className="block min-w-0 flex-1">
                    <HistoryTitle title={c.summary ?? c.title} query={props.query} selected={selected} running={running} />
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
                    className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-faint opacity-0 transition hover:bg-danger-soft hover:text-danger focus-visible:opacity-100 group-hover:opacity-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            );
          })}
        </section>
      ))}
    </>
  );
}
