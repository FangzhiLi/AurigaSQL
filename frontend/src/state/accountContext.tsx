import { createContext, useContext } from "react";
import type { AccountUser } from "../api/account";

/** The signed-in person on a shared server. Null in single-user mode, where nothing shows an account. */
export type Account = {
  user: AccountUser;
  /** This login has entered the admin code. */
  admin: boolean;
  /** The server has an admin code, so someone can enter it. */
  adminAvailable: boolean;
  rename: (name: string) => Promise<void>;
  unlockAdmin: (code: string) => Promise<void>;
  signOut: () => Promise<void>;
};

export const AccountContext = createContext<Account | null>(null);

export function useAccount(): Account | null {
  return useContext(AccountContext);
}

/** What to call the computer AurigaSQL runs on, where local models and files are. */
export function useBackendComputer(): string {
  return useAccount() ? "the server" : "this computer";
}
