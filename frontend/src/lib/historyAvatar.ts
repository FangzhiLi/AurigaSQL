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

export type HistoryAvatarShapes = Record<number, number>;
export type HistoryAvatarAssignment = {
  historyAvatar: number;
  historyAvatarVariant: number;
  historyAvatarShapes: HistoryAvatarShapes;
};

const collectionSizes = [...new Set(Object.values(HISTORY_AVATAR_COUNTS))];

export function historyAvatarAvoidCount(count: number): number {
  return Math.floor(count / 2);
}

function assignment(key: string, conversation: Conversation): HistoryAvatarAssignment {
  const index = conversation.historyAvatar ?? historyAvatarIndex(key, 2 ** 32);
  return {
    historyAvatar: index,
    historyAvatarVariant: conversation.historyAvatarVariant ?? 0,
    historyAvatarShapes: Object.fromEntries(collectionSizes.map((count) =>
      [count, conversation.historyAvatarShapes?.[count] ?? index % count])),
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
  const start = historyAvatarIndex(key, 2 ** 32);
  const chosen: HistoryAvatarShapes = {};
  for (const count of collectionSizes) {
    // Keep half the collection available for UUID-seeded selection. Independent
    // choices let every icon collection honor its own nearby exclusion window.
    const blocked = new Set(saved.slice(0, historyAvatarAvoidCount(count)).map((avatar) => avatar.historyAvatarShapes[count]));
    let candidates = Array.from({ length: count }, (_, offset) => (start + offset) % count)
      .filter((candidate) => !blocked.has(candidate));
    // Avoid replaying the preceding full collection in the same order.
    const previousRound = saved[count - 1]?.historyAvatarShapes[count];
    if (candidates.length > 1) candidates = candidates.filter((candidate) => candidate !== previousRound);
    let bestUses = Infinity;
    for (const candidate of candidates) {
      const uses = saved.filter((avatar) => avatar.historyAvatarShapes[count] === candidate).length;
      if (uses < bestUses) {
        chosen[count] = candidate;
        bestUses = uses;
      }
    }
  }
  let variant = 0;
  while (saved.some((avatar) => avatar.historyAvatarVariant === variant &&
    collectionSizes.some((count) => avatar.historyAvatarShapes[count] === chosen[count]))) variant += 1;
  return {
    historyAvatar: chosen[HISTORY_AVATAR_COUNTS.retroPets], historyAvatarVariant: variant, historyAvatarShapes: chosen,
  };
}

/** Older histories acquire saved assignments once. Existing assignments stay fixed.
 * Walk from oldest to newest so neighbours receive different shapes on migration. */
export function normalizeHistoryAvatars(conversations: Conversation[]): Conversation[] {
  const assigned: Conversation[] = [];
  const assignments = new Map<string, HistoryAvatarAssignment>();
  for (const item of buildHistoryItems(conversations).reverse()) {
    const avatar = item.primary.historyAvatarShapes !== undefined && item.primary.historyAvatarVariant !== undefined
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
