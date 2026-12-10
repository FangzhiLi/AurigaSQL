import type { SpotCandidate, ThreadAnchor } from "./canvasLayout";

/**
 * Where each thread sits on a canvas, and which cards are expanded, kept per
 * canvas work so that leaving the canvas, reloading, or remounting it (which
 * starting the first question does) brings back the same layout.
 */
export type CanvasViewport = { x: number; y: number; zoom: number };

export type StoredCanvasLayout = {
  anchors: Record<string, ThreadAnchor>;
  expanded: string[];
  /** Where the camera was when the user last left this canvas. */
  viewport?: CanvasViewport;
};

type StoredEntry = StoredCanvasLayout & { touchedAt: number };

export const CANVAS_LAYOUT_STORAGE_KEY = "aurigasql.canvas-layout.v1";
const MAX_WORKS = 100;

export type StorageLike = Pick<Storage, "getItem" | "setItem">;

let override: StorageLike | null = null;

/** Keep layouts somewhere other than this browser (a signed-in user's are on the server); null goes back. */
export function setCanvasLayoutStorage(storage: StorageLike | null) {
  override = storage;
}

function defaultStorage(): StorageLike | null {
  if (override) return override;
  try {
    return typeof window !== "undefined" ? window.localStorage : null;
  } catch {
    return null;
  }
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function readAnchor(value: unknown): ThreadAnchor | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (isFiniteNumber(record.cx) && isFiniteNumber(record.top)) return { cx: record.cx, top: record.top };
  if (isFiniteNumber(record.dx) && isFiniteNumber(record.dy)) return { dx: record.dx, dy: record.dy };
  return null;
}

function readViewport(value: unknown): CanvasViewport | null {
  if (!value || typeof value !== "object") return null;
  const record = value as Record<string, unknown>;
  if (!isFiniteNumber(record.x) || !isFiniteNumber(record.y) || !isFiniteNumber(record.zoom) || record.zoom <= 0) return null;
  return { x: record.x, y: record.y, zoom: record.zoom };
}

function readAll(storage: StorageLike | null): Record<string, StoredEntry> {
  if (!storage) return {};
  try {
    const parsed = JSON.parse(storage.getItem(CANVAS_LAYOUT_STORAGE_KEY) ?? "{}") as unknown;
    if (!parsed || typeof parsed !== "object") return {};
    const out: Record<string, StoredEntry> = {};
    Object.entries(parsed as Record<string, unknown>).forEach(([workId, raw]) => {
      if (!raw || typeof raw !== "object") return;
      const entry = raw as Record<string, unknown>;
      const anchors: Record<string, ThreadAnchor> = {};
      if (entry.anchors && typeof entry.anchors === "object") {
        Object.entries(entry.anchors as Record<string, unknown>).forEach(([threadId, value]) => {
          const anchor = readAnchor(value);
          if (anchor) anchors[threadId] = anchor;
        });
      }
      const expanded = Array.isArray(entry.expanded) ? entry.expanded.filter((id): id is string => typeof id === "string") : [];
      const viewport = readViewport(entry.viewport);
      out[workId] = { anchors, expanded, ...(viewport ? { viewport } : {}), touchedAt: isFiniteNumber(entry.touchedAt) ? entry.touchedAt : 0 };
    });
    return out;
  } catch {
    return {};
  }
}

export function loadCanvasLayout(workId: string, storage: StorageLike | null = defaultStorage()): StoredCanvasLayout {
  const entry = readAll(storage)[workId];
  return { anchors: entry?.anchors ?? {}, expanded: entry?.expanded ?? [], ...(entry?.viewport ? { viewport: entry.viewport } : {}) };
}

function writeAll(storage: StorageLike, all: Record<string, StoredEntry>) {
  const kept = Object.entries(all)
    .sort((a, b) => b[1].touchedAt - a[1].touchedAt)
    .slice(0, MAX_WORKS);
  try {
    storage.setItem(CANVAS_LAYOUT_STORAGE_KEY, JSON.stringify(Object.fromEntries(kept)));
  } catch {
    // Storage full or unavailable: the layout still works for this session.
  }
}

export function saveCanvasLayout(
  workId: string,
  layout: StoredCanvasLayout,
  storage: StorageLike | null = defaultStorage(),
  now = Date.now(),
) {
  if (!storage) return;
  const all = readAll(storage);
  // The viewport is saved on its own (on every camera move); keep it.
  const viewport = layout.viewport ?? all[workId]?.viewport;
  all[workId] = { anchors: layout.anchors, expanded: layout.expanded, ...(viewport ? { viewport } : {}), touchedAt: now };
  writeAll(storage, all);
}

/**
 * Drops anchors of threads that no longer exist, on every canvas, and the
 * canvases left with none (deleted canvases). Canvases that never had any
 * anchors (a viewport saved before the first question) are kept.
 */
export function pruneCanvasLayouts(knownThreadIds: ReadonlySet<string>, storage: StorageLike | null = defaultStorage()) {
  if (!storage) return;
  const all = readAll(storage);
  let changed = false;
  Object.entries(all).forEach(([workId, entry]) => {
    const ids = Object.keys(entry.anchors);
    const kept = ids.filter((id) => knownThreadIds.has(id));
    if (kept.length === ids.length) return;
    changed = true;
    if (kept.length === 0) {
      delete all[workId];
      return;
    }
    entry.anchors = Object.fromEntries(kept.map((id) => [id, entry.anchors[id]]));
  });
  if (changed) writeAll(storage, all);
}

/** Saves only where the camera is, leaving the rest of the canvas's layout alone. */
export function saveCanvasViewport(
  workId: string,
  viewport: CanvasViewport,
  storage: StorageLike | null = defaultStorage(),
  now = Date.now(),
) {
  if (!storage || !readViewport(viewport)) return;
  const all = readAll(storage);
  const entry = all[workId] ?? { anchors: {}, expanded: [], touchedAt: now };
  all[workId] = { ...entry, viewport: { x: viewport.x, y: viewport.y, zoom: viewport.zoom }, touchedAt: now };
  writeAll(storage, all);
}

// ---------------------------------------------------------------------------
// Pending spawns: where a submitted question box was, until its conversation
// exists. Kept in memory, outside React, because submitting the first
// question of a canvas remounts the canvas.
// ---------------------------------------------------------------------------

const PENDING_TTL_MS = 2 * 60 * 1000;
const pending = new Map<string, { spot: SpotCandidate; at: number }>();

export function rootSpawnKey(query: string) {
  return `root:${query.trim()}`;
}

export function followUpSpawnKey(parentThreadId: string, parentNodeId: string) {
  return `follow-up:${parentThreadId}:${parentNodeId}`;
}

export function registerPendingSpawn(key: string, spot: SpotCandidate, now = Date.now()) {
  pending.set(key, { spot, at: now });
}

/** Reads without removing, so a repeated effect run sees the same answer. */
export function peekPendingSpawn(key: string, now = Date.now()): SpotCandidate | null {
  const entry = pending.get(key);
  if (!entry) return null;
  if (now - entry.at > PENDING_TTL_MS) {
    pending.delete(key);
    return null;
  }
  return entry.spot;
}

export function clearPendingSpawn(key: string) {
  pending.delete(key);
}
