import type { Conversation } from "../state/types";
import type { HistoryIconStyle } from "./historyIcons";
import { buildHistoryItems, conversationWorkId } from "./conversationHistory";

export const HISTORY_AVATAR_COUNTS: Record<Exclude<HistoryIconStyle, "off">, number> = {
  retroPets: 12, pets: 12, starSketch: 12, starSeal: 10, retroData: 10, retroBlobs: 10,
};

/* FNV-1a preserves the avatars of conversations saved before explicit assignment. */
export function historyAvatarIndex(seed: string, count: number): number {
  let hash = 0x811c9dc5;
  for (let i = 0; i < seed.length; i += 1) {
    hash ^= seed.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0) % count;
}

/** Assign once per work. Avoid the three most recent works in every icon set,
 * including when Settings switches between the 10- and 12-icon collections. */
export function assignHistoryAvatar(conversations: Conversation[], conversation: Conversation): number {
  const key = conversationWorkId([...conversations, conversation], conversation);
  const history = buildHistoryItems(conversations);
  const existing = history.find((item) => item.key === key);
  if (existing) return existing.primary.historyAvatar ?? historyAvatarIndex(key, 2 ** 32);

  const recent = history.slice(0, 3).map((item) =>
    item.primary.historyAvatar ?? historyAvatarIndex(item.key, 2 ** 32));
  const counts = [...new Set(Object.values(HISTORY_AVATAR_COUNTS))];
  const start = historyAvatarIndex(key, 2 ** 32);
  // Ten and twelve repeat every sixty slots; three exclusions per set leave room.
  for (let offset = 0; offset < 60; offset += 1) {
    const candidate = start + offset;
    if (counts.every((count) => recent.every((avatar) => avatar % count !== candidate % count))) {
      return candidate;
    }
  }
  return start;
}
