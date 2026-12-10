import type { AccountUser } from "../../api/account";
import { cn } from "../../lib/cn";
import { userInitials, userTone } from "../../lib/userAvatar";

const SIZES = {
  xs: "h-5 w-5 text-[9px]",
  sm: "h-7 w-7 text-[11px]",
  md: "h-8 w-8 text-[12px]",
  lg: "h-9 w-9 text-[14px]",
};

/** Initials on a soft color. Decorative: the name is always next to it, or on its button. */
export function UserAvatar({ user, size = "sm", className }: { user: AccountUser; size?: keyof typeof SIZES; className?: string }) {
  return (
    <span
      aria-hidden="true"
      data-tone={userTone(user.id)}
      className={cn(
        "user-avatar flex shrink-0 select-none items-center justify-center rounded-full font-semibold leading-none",
        SIZES[size],
        className,
      )}
    >
      {userInitials(user.name)}
    </span>
  );
}
