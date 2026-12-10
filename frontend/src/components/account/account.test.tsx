import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { AccountContext, type Account } from "../../state/accountContext";
import { HomeHero } from "../home/HomeHero";
import { HomeSidebar } from "../home/HomeSidebar";
import { QuestionBubble, ReplyAvatar } from "../result/AgentResultPage";

// api/client reads this when it is first imported.
vi.hoisted(() => {
  Object.assign(globalThis, { window: globalThis.window ?? {} });
});

const signedIn: Account = {
  user: { id: "u1", name: "Alex Chen" }, admin: false, adminAvailable: true,
  rename: async () => {}, unlockAdmin: async () => {}, signOut: async () => true,
};
const render = (node: ReactNode, account: Account | null) =>
  renderToStaticMarkup(<AccountContext.Provider value={account}>{node}</AccountContext.Provider>);

const sidebar = <HomeSidebar conversations={[]} onNewFlow={() => {}} onOpen={() => {}} />;

describe("with someone signed in", () => {
  it("puts their name where Settings was; Settings is in the menu it opens", () => {
    const html = render(sidebar, signedIn);
    expect(html).toContain("Alex Chen");
    expect(html).toContain(">AC<");
    expect(html).not.toContain('aria-label="Settings"');
    expect(html).not.toContain(">Settings<");
  });

  it("greets them and marks who said what in a chat", () => {
    expect(render(<HomeHero />, signedIn)).toContain("Hi Alex,");
    expect(render(<QuestionBubble text="How many?" />, signedIn)).toContain(">AC<");
    expect(render(<ReplyAvatar />, signedIn)).toContain("<svg");
  });
});

describe("in single-user mode", () => {
  it("looks as it always has: a Settings row and no account anywhere", () => {
    const html = render(sidebar, null);
    expect(html).toContain(">Settings<");
    expect(html).not.toContain("user-avatar");
    expect(render(<HomeHero />, null)).toContain("Hi, I&#x27;m");
    expect(render(<QuestionBubble text="How many?" />, null)).not.toContain("user-avatar");
    expect(render(<ReplyAvatar />, null)).toBe("");
  });
});
