import type { ReactNode } from "react";

export function IconHint({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <div className="group relative">
      {children}
      <div className="pointer-events-none absolute right-0 top-[calc(100%+8px)] z-30 opacity-0 transition-opacity duration-150 group-hover:opacity-100">
        <div className="whitespace-nowrap rounded-xl border border-line bg-card px-3 py-1.5 text-[12px] text-ink shadow-sm">
          {label}
        </div>
      </div>
    </div>
  );
}
