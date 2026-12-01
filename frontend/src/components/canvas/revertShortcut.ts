import type { CardData } from "./ThreadNodeCard";

/** True when `event` is a bare R press (not auto-repeat) that should revert the selected card's turn. */
export function shouldTriggerRevertShortcut(event: KeyboardEvent, selected: CardData | undefined): boolean {
  if (event.key.toLowerCase() !== "r" || event.repeat) return false;
  if (event.ctrlKey || event.metaKey || event.altKey) return false;
  const target = event.target as HTMLElement | null;
  if (target?.closest("input, textarea, select, [contenteditable='true']")) return false;
  return selected?.revert?.status === "available";
}
