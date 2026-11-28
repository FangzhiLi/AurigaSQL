import { EyeOff } from "lucide-react";

export function TemporaryChatControl({ active, onToggle, disabled }: {
  active: boolean;
  onToggle: () => void;
  disabled?: boolean;
}) {
  if (active) {
    return (
      <div className="inline-flex h-9 shrink-0 items-center gap-2 rounded-full border border-line bg-card px-3 text-[13px] font-medium text-ink">
        <EyeOff aria-hidden="true" className="h-4 w-4 text-muted" />
        <span title="This chat stays out of history.">Temporary Chat</span>
        <button
          type="button"
          aria-label="Exit temporary chat"
          onClick={onToggle}
          className="rounded-full px-2 py-0.5 text-[12px] text-muted transition hover:bg-hover hover:text-ink"
        >
          Exit
        </button>
      </div>
    );
  }

  return (
    <button
      type="button"
      title="Start a chat that stays out of history"
      onClick={onToggle}
      disabled={disabled}
      className="inline-flex h-9 shrink-0 items-center gap-2 rounded-full border border-line bg-card/75 px-3 text-[13px] font-medium text-muted transition hover:bg-hover hover:text-ink disabled:opacity-50"
    >
      <EyeOff aria-hidden="true" className="h-4 w-4" />
      Temporary Chat
    </button>
  );
}
