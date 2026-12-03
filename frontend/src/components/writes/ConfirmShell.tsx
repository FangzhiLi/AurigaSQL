import type { ReactNode } from "react";
import { Sparkles } from "lucide-react";
import { cn } from "../../lib/cn";

export type CardVariant = "chat" | "canvas";

/** Shared frame of the confirm cards. It stands in for the progress card while the agent waits:
 *  the same sparkle icon and a question as the title (a status line under it is optional). It
 *  draws its own frame in chat and on the canvas (the canvas node is frameless while it asks). */
export function ConfirmShell({
  variant,
  title,
  status,
  icon,
  children,
}: {
  variant: CardVariant;
  title: string;
  status?: string;
  icon?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      className={cn(
        "text-[13px] leading-relaxed text-ink",
        variant === "chat" && "rounded-2xl border border-accent/40 bg-accent-soft/40 p-4 shadow-sm",
        variant === "canvas" && "rounded-2xl border border-accent/60 bg-accent-soft/60 px-4 py-3 shadow-sm",
      )}
    >
      <div className="mb-2.5 flex items-center gap-3">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent">
          {icon ?? <Sparkles className="h-4 w-4" />}
        </span>
        <div className="min-w-0">
          <div className="text-[14px] font-semibold leading-snug text-ink">{title}</div>
          {status && <div className="text-[12px] text-muted">{status}</div>}
        </div>
      </div>
      {children}
    </section>
  );
}

export function CardLines({ lines }: { lines: string[] }) {
  return (
    <div className="nopan nowheel max-h-[200px] overflow-y-auto overscroll-contain whitespace-pre-wrap break-words rounded-xl border border-line bg-card px-3 py-2 text-[12px] text-ink">
      {lines.map((line, i) => (
        <div key={i}>{line}</div>
      ))}
    </div>
  );
}

export function CardError({ message }: { message: string | null | undefined }) {
  return message ? <div className="mt-2 text-[12px] text-danger">{message}</div> : null;
}

/** Secondary on the left, primary rightmost, bottom-right; an optional note on the left. */
export function CardButtons({
  secondary,
  primary,
  disabled,
  note,
}: {
  secondary?: { label: string; onClick: () => void };
  primary: { label: string; onClick: () => void };
  disabled?: boolean;
  note?: string;
}) {
  return (
    <div className="nodrag nopan mt-3 flex flex-wrap items-center justify-end gap-x-3 gap-y-2">
      {/* The note keeps one line; on a narrow card it takes a row of its own above the buttons. */}
      {note && <span className="mr-auto whitespace-nowrap text-[12px] text-muted">{note}</span>}
      <span className="flex shrink-0 items-center gap-2">
        {secondary && (
          <button
            type="button"
            disabled={disabled}
            onClick={secondary.onClick}
            className="rounded-full border border-line bg-card px-3.5 py-1.5 text-[13px] font-medium text-ink hover:bg-hover disabled:cursor-not-allowed disabled:opacity-40"
          >
            {secondary.label}
          </button>
        )}
        <button
          type="button"
          disabled={disabled}
          onClick={primary.onClick}
          className="rounded-full bg-invert px-3.5 py-1.5 text-[13px] font-medium text-invert-ink hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {primary.label}
        </button>
      </span>
    </div>
  );
}
