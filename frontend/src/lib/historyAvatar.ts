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

export type HistoryAvatarAssignment = { historyAvatar: number; historyAvatarVariant: number };

function assignment(key: string, conversation: Conversation): HistoryAvatarAssignment {
  return {
    historyAvatar: conversation.historyAvatar ?? historyAvatarIndex(key, 2 ** 32),
    historyAvatarVariant: conversation.historyAvatarVariant ?? 0,
  };
}

/** Assign once per work: distinct nearby shapes, least-used shapes first, and a
 * unique shape/colour combination across all saved works in every icon set. */
export function assignHistoryAvatar(conversations: Conversation[], conversation: Conversation): HistoryAvatarAssignment {
  const key = conversationWorkId([...conversations, conversation], conversation);
  const history = buildHistoryItems(conversations);
  const existing = history.find((item) => item.key === key);
  if (existing) return assignment(key, existing.primary);

  const saved = history.map((item) => assignment(item.key, item.primary));
  const recent = saved.slice(0, 3);
  const counts = [...new Set(Object.values(HISTORY_AVATAR_COUNTS))];
  const start = historyAvatarIndex(key, 2 ** 32);
  let chosen = start;
  let bestScore = Infinity;
  // Ten and twelve repeat every sixty slots; three exclusions per set leave room.
  for (let offset = 0; offset < 60; offset += 1) {
    const candidate = start + offset;
    if (counts.every((count) => recent.every(({ historyAvatar }) => historyAvatar % count !== candidate % count))) {
      // Prefer unused pet shapes, then unused shapes in the smaller collections.
      const uses = (count: number) => saved.filter(({ historyAvatar }) => historyAvatar % count === candidate % count).length;
      const score = uses(12) * (saved.length + 1) + uses(10);
      if (score < bestScore) {
        chosen = candidate;
        bestScore = score;
      }
    }
  }
  let variant = 0;
  while (saved.some((avatar) => avatar.historyAvatarVariant === variant &&
    counts.some((count) => avatar.historyAvatar % count === chosen % count))) variant += 1;
  return { historyAvatar: chosen, historyAvatarVariant: variant };
}

/** Older histories acquire saved assignments once. Existing assignments stay fixed.
 * Walk from oldest to newest so neighbours receive different shapes on migration. */
export function normalizeHistoryAvatars(conversations: Conversation[]): Conversation[] {
  const assigned: Conversation[] = [];
  const assignments = new Map<string, HistoryAvatarAssignment>();
  for (const item of buildHistoryItems(conversations).reverse()) {
    const avatar = item.primary.historyAvatar !== undefined && item.primary.historyAvatarVariant !== undefined
      ? assignment(item.key, item.primary)
      : assignHistoryAvatar(assigned, item.primary);
    assignments.set(item.key, avatar);
    assigned.unshift(...item.conversations.map((conversation) => ({ ...conversation, ...avatar })));
  }
  return conversations.map((conversation) => ({
    ...conversation, ...assignments.get(conversationWorkId(conversations, conversation)),
  }));
}

/** Spread the first variants visibly, then fill smaller gaps. The angle stays
 * within 36 degrees of the original palette and is deterministic on every render. */
export function historyAvatarHue(variant: number): number {
  if (variant === 0) return 0;
  let n = Math.ceil(variant / 2);
  let fraction = 0;
  let weight = 0.5;
  while (n > 0) {
    fraction += (n % 2) * weight;
    n = Math.floor(n / 2);
    weight /= 2;
  }
  return fraction * 36 * (variant % 2 === 1 ? -1 : 1);
}
