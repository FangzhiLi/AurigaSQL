import type { ReactNode } from "react";
import type { QueryMode } from "../state/types";
import { cn } from "../lib/cn";
import { FlowModeSwitch } from "./FlowModeSwitch";

export function ChatHeader(props: {
  mode?: QueryMode;
  onModeChange: (mode: QueryMode) => void;
  divider?: boolean;
  children?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className={cn(
      "flex shrink-0 bg-transparent px-6 py-2.5",
      props.divider && "border-b border-line/80",
    )}>
      <div className="mx-auto flex min-h-10 w-full max-w-[1480px] items-center gap-3 sm:gap-10 xl:gap-14">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-3">
          <FlowModeSwitch mode={props.mode ?? "agent"} onModeChange={props.onModeChange} />
          {props.children}
        </div>
        {props.actions}
      </div>
    </header>
  );
}
