import type { DataSource, DemoGroupId } from "../api/bff";

/** Confirm text before deleting a saved connection. */
export function deleteConnectionMessage(source: DataSource, inUseByCurrentChat: boolean): string {
  const base = `Delete connection "${source.display_name}"?`;
  return inUseByCurrentChat
    ? `${base} This chat uses it — you can still read the chat, but you won't be able to ask follow-ups.`
    : base;
}

/** Confirm text before disconnecting a demo database group. */
export function disconnectDemoGroupMessage(groupId: DemoGroupId): string {
  return `Disconnect ${groupId.replaceAll("_", "-")} data sources?`;
}

/** The picked source, if it still exists and is ready; otherwise Auto (null). */
export function resolveSelectedSource(sources: DataSource[], selectedId: string | null): DataSource | null {
  if (!selectedId) return null;
  return sources.find((source) => source.id === selectedId && source.ready) ?? null;
}

/** Sources for the chat page's Data tab. The app's list wins even when empty (everything was
 *  disconnected); the page's own fallback is only for callers that pass no list at all. */
export function chatSidebarSources(appSources: DataSource[] | undefined, fallback: DataSource[]): DataSource[] {
  return appSources ?? fallback;
}

/** The one delete path for saved connections, used by the home and chat pages alike:
 *  confirm, delete, then refresh the app-wide source list. Errors reach the caller. */
export async function confirmAndDeleteConnection(
  source: DataSource,
  inUseByCurrentChat: boolean,
  deps: {
    confirm: (message: string) => boolean;
    remove: (connectionId: string) => Promise<unknown>;
    refresh: () => Promise<unknown>;
  },
): Promise<boolean> {
  if (!source.connection_id) return false;
  if (!deps.confirm(deleteConnectionMessage(source, inUseByCurrentChat))) return false;
  await deps.remove(source.connection_id);
  await deps.refresh();
  return true;
}

/** Reset a demo source to its original data. Only a failed reset reports an error and rejects;
 *  once the reset has landed, a failing refresh is silent (the next refresh catches up). */
export async function resetSourceFlow(
  source: DataSource,
  deps: {
    reset: (sourceId: string) => Promise<{ reset_write_ids: string[] }>;
    onReset: (writeIds: string[]) => void;
    refresh: () => Promise<unknown>;
    success: (message: string) => void;
    error: (message: string) => void;
  },
): Promise<void> {
  let writeIds: string[];
  try {
    writeIds = (await deps.reset(source.id)).reset_write_ids;
  } catch (error) {
    deps.error(error instanceof Error ? error.message : String(error));
    throw error;
  }
  deps.onReset(writeIds);
  deps.success(`${source.display_name} is back to the original`);
  try {
    await deps.refresh();
  } catch {
    // The reset is done; a stale list heals on the next refresh.
  }
}
