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
