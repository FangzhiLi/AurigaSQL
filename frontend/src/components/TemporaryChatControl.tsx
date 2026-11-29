import { EyeOff } from "lucide-react";
import { cn } from "../lib/cn";

export function TemporaryChatControl({ active, onToggle, disabled }: {
  active: boolean;
  onToggle: () => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      title={active ? "Turn off Temporary Chat and discard the session" : "Start a chat that stays out of history"}
      onClick={onToggle}
      disabled={disabled}
      className={cn(
        "inline-flex h-9 shrink-0 items-center gap-2 rounded-full border px-3 text-[13px] font-medium transition-colors disabled:opacity-50",
        active
          ? "border-accent/40 bg-accent-soft text-accent"
          : "border-line bg-card/75 text-muted hover:bg-hover hover:text-ink",
      )}
    >
      <EyeOff aria-hidden="true" className="h-4 w-4" />
      Temporary Chat
    </button>
  );
}
