import type { ReactNode } from "react";
import { cn } from "../../lib/cn";

export type CardVariant = "chat" | "canvas";

/** Shared frame of the confirm cards. In chat it is a card of its own; on the canvas the node
 *  card already provides the frame, so only the content styling is applied. */
export function ConfirmShell({ variant, title, children }: { variant: CardVariant; title: string; children: ReactNode }) {
  return (
    <section
      className={cn(
        "text-[13px] leading-relaxed text-ink",
        variant === "chat" && "rounded-2xl border border-accent/40 bg-accent-soft/40 p-4 shadow-sm",
      )}
    >
      <div className="mb-2 text-[13px] font-semibold text-accent">{title}</div>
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

/** Secondary on the left, primary rightmost, bottom-right. */
export function CardButtons({
  secondary,
  primary,
  disabled,
}: {
  secondary?: { label: string; onClick: () => void };
  primary: { label: string; onClick: () => void };
  disabled?: boolean;
}) {
  return (
    <div className="nodrag nopan mt-3 flex items-center justify-end gap-2">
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
    </div>
  );
}
