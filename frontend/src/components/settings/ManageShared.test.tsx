import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AccountContext, type Account } from "../../state/accountContext";
import { ManageShared } from "./ManageShared";

const signedIn: Account = {
  user: { id: "u1", name: "Alex Chen" }, admin: false, adminAvailable: true,
  rename: async () => {}, unlockAdmin: async () => {}, signOut: async () => true,
};
const render = (node: ReactNode, account: Account | null) =>
  renderToStaticMarkup(<AccountContext.Provider value={account}>{node}</AccountContext.Provider>);

describe("Manage beside the shared models", () => {
  it("shows only while there is a code left to enter", () => {
    expect(render(<ManageShared onUnlocked={() => {}} />, signedIn)).toContain("Manage");
    expect(render(<ManageShared onUnlocked={() => {}} />, { ...signedIn, admin: true })).toBe("");
    expect(render(<ManageShared onUnlocked={() => {}} />, { ...signedIn, adminAvailable: false })).toBe("");
    expect(render(<ManageShared onUnlocked={() => {}} />, null)).toBe("");
  });
});
