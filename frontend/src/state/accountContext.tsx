import { createContext, useContext } from "react";
import type { AccountUser } from "../api/account";
import { DESKTOP_APP } from "../api/server";

/** The signed-in person on a shared server. Null in single-user mode, where nothing shows an account. */
export type Account = {
  user: AccountUser;
  /** This login has entered the admin code. */
  admin: boolean;
  /** The server has an admin code, so someone can enter it. */
  adminAvailable: boolean;
  rename: (name: string) => Promise<void>;
  unlockAdmin: (code: string) => Promise<void>;
  /** Resolves to false, still signed in, when something can't be saved first; `discard` goes on anyway. */
  signOut: (discard?: boolean) => Promise<boolean>;
};

export const AccountContext = createContext<Account | null>(null);

export function useAccount(): Account | null {
  return useContext(AccountContext);
}

/** What to call the computer AurigaSQL runs on, where local models and files are. */
export function useBackendComputer(): string {
  return useAccount() && !DESKTOP_APP ? "the server" : "this computer";
}
