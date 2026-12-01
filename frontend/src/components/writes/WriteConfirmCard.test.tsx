import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { RevertPlan, WriteSummary } from "../../state/types";
import { WriteConfirmCard } from "./WriteConfirmCard";
import { RevertConfirmCard } from "./RevertConfirmCard";
import { guardAnswer } from "./guardAnswer";

const write: WriteSummary = {
  writeId: "w1", turn: 0, table: "orders", kind: "update", rowCount: 2, status: "pending",
  rows: [
    { before: { id: 1042, status: "pending" }, after: { id: 1042, status: "cancelled" } },
    { before: { id: 1043, status: "pending" }, after: { id: 1043, status: "cancelled" } },
  ],
};
const noop = () => {};

function plan(over: Partial<RevertPlan>): RevertPlan {
  return {
    revertId: "r1", sourceId: "s", status: "ok", reason: "", startedByButton: false,
    blockedRows: [], sql: [], answering: false,
    writes: [{ writeId: "w1", threadLabel: "Thread A", table: "orders", kind: "update", rows: write.rows }],
    ...over,
  };
}

describe("WriteConfirmCard", () => {
  it("shows the title, numbered rows and the buttons with the primary last", () => {
    const html = renderToStaticMarkup(<WriteConfirmCard variant="chat" write={write} onAnswer={noop} />);
    expect(html).toContain("AurigaSQL wants to change data");
    expect(html).toContain("1. #1042 status pending → cancelled");
    expect(html).toContain("2. #1043 status pending → cancelled");
    expect(html).toContain(">Don&#x27;t apply</button>");
    expect(html).toContain(">Apply</button>");
    expect(html.indexOf("Don&#x27;t apply")).toBeLessThan(html.indexOf(">Apply<"));
    expect(html).not.toContain("aria-label");
  });

  it("renders the same content on the canvas", () => {
    const html = renderToStaticMarkup(<WriteConfirmCard variant="canvas" write={write} onAnswer={noop} />);
    expect(html).toContain("AurigaSQL wants to change data");
    expect(html).toContain(">Apply</button>");
  });

  it.each([
    ["applied", "Applied · update 2 rows in orders"],
    ["discarded", "Discarded"],
    ["reverted", "Reverted"],
  ] as const)("collapses a %s write to one line without buttons", (status, line) => {
    const html = renderToStaticMarkup(<WriteConfirmCard variant="chat" write={{ ...write, status }} onAnswer={noop} />);
    expect(html).toContain(line);
    expect(html).not.toContain("<button");
    expect(html).not.toContain("wants to change data");
  });
});

describe("RevertConfirmCard", () => {
  it("ok: asks to revert and puts Revert last", () => {
    const html = renderToStaticMarkup(<RevertConfirmCard variant="chat" plan={plan({})} onAnswer={noop} onDismiss={noop} />);
    expect(html).toContain("AurigaSQL wants to revert a change");
    expect(html).toContain("1. #1042 status cancelled → pending");
    expect(html.indexOf(">Cancel<")).toBeLessThan(html.indexOf(">Revert<"));
  });

  it("cascade: lists writes newest first with thread labels and Revert all", () => {
    const writes = [
      { writeId: "w3", threadLabel: "Newest thread", table: "orders", kind: "update", rows: write.rows },
      { writeId: "w2", threadLabel: "Middle thread", table: "orders", kind: "insert", rows: [] },
      { writeId: "w1", threadLabel: "Oldest thread", table: "orders", kind: "update", rows: write.rows },
    ];
    const html = renderToStaticMarkup(
      <RevertConfirmCard variant="canvas" plan={plan({ status: "cascade", writes })} onAnswer={noop} onDismiss={noop} />,
    );
    expect(html).toContain("Reverting this needs 2 later changes reverted first");
    expect(html.indexOf("Newest thread")).toBeLessThan(html.indexOf("Middle thread"));
    expect(html.indexOf("Middle thread")).toBeLessThan(html.indexOf("Oldest thread"));
    expect(html.indexOf(">Cancel<")).toBeLessThan(html.indexOf(">Revert all<"));
  });

  it("disables both buttons while the answer is in flight", () => {
    const html = renderToStaticMarkup(<RevertConfirmCard variant="chat" plan={plan({ answering: true })} onAnswer={noop} onDismiss={noop} />);
    expect(html.match(/disabled=""/g)).toHaveLength(2);
  });

  it("blocked: shows the reason, rows and SQL with only Dismiss", () => {
    const html = renderToStaticMarkup(
      <RevertConfirmCard
        variant="chat"
        plan={plan({
          status: "blocked", reason: "Rows changed outside AurigaSQL",
          blockedRows: [{ table: "orders", key: { id: 1042 }, expected: { status: "cancelled" }, current: { status: "shipped" }, foundByWrite: null }],
          sql: ["UPDATE orders SET status = 'pending' WHERE id = 1042"],
        })}
        onAnswer={noop}
        onDismiss={noop}
      />,
    );
    expect(html).toContain("Rows changed outside AurigaSQL");
    expect(html).toContain("1042");
    expect(html).toContain("shipped");
    expect(html).toContain("UPDATE orders SET status");
    expect(html).toContain(">Dismiss</button>");
    expect(html).not.toContain(">Revert");
    expect(html.match(/<button/g)).toHaveLength(1);
  });

  it("labels a value found by a later write instead of 'now'", () => {
    const html = renderToStaticMarkup(
      <RevertConfirmCard
        variant="chat"
        plan={plan({
          status: "blocked", reason: "r",
          blockedRows: [{ table: "orders", key: { id: 1 }, expected: { status: "a" }, current: { status: "b" }, foundByWrite: "w9" }],
        })}
        onAnswer={noop}
        onDismiss={noop}
      />,
    );
    expect(html).toContain("found by write w9");
    expect(html).not.toContain("now ");
  });

  it("error plan shows the server message with only Dismiss", () => {
    const html = renderToStaticMarkup(
      <RevertConfirmCard variant="chat" plan={plan({ error: "plan expired" })} onAnswer={noop} onDismiss={noop} />,
    );
    expect(html).toContain("plan expired");
    expect(html).toContain(">Dismiss</button>");
    expect(html).not.toContain(">Revert<");
  });
});

describe("guardAnswer", () => {
  it("returns null on success and a one-line message when the answer rejects", async () => {
    expect(await guardAnswer(async () => {})).toBeNull();
    expect(await guardAnswer(async () => { throw new Error("network down\nstack"); })).toBe("network down");
    expect(await guardAnswer(() => { throw "boom"; })).toBe("boom");
  });
});
