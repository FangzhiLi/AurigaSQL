import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { AccountContext, type Account } from "../../state/accountContext";
import { HomeHero } from "../home/HomeHero";
import { HomeSidebar } from "../home/HomeSidebar";
import { LoginPage, ServerProblem } from "./LoginPage";
import { LoginScene } from "./LoginScene";

// api/client reads this when it is first imported.
vi.hoisted(() => {
  Object.assign(globalThis, { window: globalThis.window ?? {} });
});

// Its icon package only loads in a browser build.
vi.mock("../ModelPicker", () => ({ ModelPicker: () => null }));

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

  it("greets them by name", () => {
    expect(render(<HomeHero />, signedIn)).toContain("Hi Alex,");
  });
});

describe("in single-user mode", () => {
  it("looks as it always has: a Settings row and no account anywhere", () => {
    const html = render(sidebar, null);
    expect(html).toContain(">Settings<");
    expect(html).not.toContain("user-avatar");
    expect(render(<HomeHero />, null)).toContain("Hi, I&#x27;m");
  });
});

describe("the login page", () => {
  const scene = (card: ReactNode, leaving = false) =>
    render(<LoginScene leaving={leaving} onGone={() => {}}>{card}</LoginScene>, null);

  it("welcomes people in front of a home page nobody can use or hear", () => {
    const html = scene(<LoginPage opening={false} onSignedIn={() => {}} />);
    expect(html).toContain("Tell us your name to get started.");
    expect(html).toContain("Sample questions");
    const card = html.slice(html.indexOf("data-card"));
    expect(card).not.toContain("Sample questions");
    expect(html.match(/<div inert=""/g)).toHaveLength(2);
    expect(html).toMatch(/aria-hidden="true"[^>]*><div[^>]*><div inert/);
  });

  it("can't be used while their chats load, or once it is leaving", () => {
    expect(scene(<LoginPage opening onSignedIn={() => {}} />)).toMatch(/<button type="submit" disabled/);
    expect(scene(<ServerProblem message="Can't reach it." busy onRetry={() => {}} />)).toMatch(/disabled=""[^>]*>Try again/);
    expect(scene(null, true)).toMatch(/<main inert=""/);
  });
});
