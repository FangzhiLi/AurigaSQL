export type CanvasRect = { x: number; y: number; width: number; height: number };
export type CanvasViewport = { x: number; y: number; zoom: number };

/**
 * The part of the canvas host that is not covered by floating chrome
 * (left panel, inspector, toolbars), in screen pixels relative to the host.
 */
export function visibleCanvasRect(
  host: { width: number; height: number },
  chrome: { left: number; right: number },
  embedded: boolean,
): CanvasRect {
  const paddingX = embedded ? 88 : 120;
  const paddingY = embedded ? 88 : 120;
  // The tool rail floats on the left edge (to x≈76, or ≈56 embedded); keep content clear of it.
  const railInset = embedded ? 64 : 96;
  const x = Math.max(railInset, chrome.left + paddingX / 2);
  return {
    x,
    y: paddingY / 2,
    width: Math.max(360, host.width - x - chrome.right - paddingX / 2),
    height: Math.max(260, host.height - paddingY),
  };
}

function revealDelta(start: number, size: number, visibleStart: number, visibleSize: number) {
  // Too big to fit: show its leading edge.
  if (size > visibleSize) return visibleStart - start;
  if (start < visibleStart) return visibleStart - start;
  const overflow = start + size - (visibleStart + visibleSize);
  return overflow > 0 ? -overflow : 0;
}

/**
 * The smallest pan, at the same zoom, that brings `bounds` (flow coordinates)
 * fully inside `visible` (screen coordinates). Returns null when it is
 * already visible.
 */
export function panToReveal(
  viewport: CanvasViewport,
  bounds: CanvasRect,
  visible: CanvasRect,
): CanvasViewport | null {
  const values = [bounds.x, bounds.y, bounds.width, bounds.height, viewport.x, viewport.y, viewport.zoom];
  if (!values.every(Number.isFinite) || viewport.zoom <= 0) return null;
  const screenX = bounds.x * viewport.zoom + viewport.x;
  const screenY = bounds.y * viewport.zoom + viewport.y;
  const dx = revealDelta(screenX, bounds.width * viewport.zoom, visible.x, visible.width);
  const dy = revealDelta(screenY, bounds.height * viewport.zoom, visible.y, visible.height);
  if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return null;
  return { x: viewport.x + dx, y: viewport.y + dy, zoom: viewport.zoom };
}
