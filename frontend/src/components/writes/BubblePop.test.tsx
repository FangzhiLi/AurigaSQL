import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { BubblePop } from "./BubblePop";

describe("BubblePop", () => {
  it("passes the card through while idle", () => {
    expect(renderToStaticMarkup(<BubblePop popping={false}><i>card</i></BubblePop>)).toBe("<i>card</i>");
  });

  it("pops the card and bursts bubbles from its edge while popping", () => {
    const html = renderToStaticMarkup(<BubblePop popping><i>card</i></BubblePop>);
    expect(html).toContain('class="confirm-pop pointer-events-none"><i>card</i>');
    expect(html.match(/bubble-burst/g)).toHaveLength(18);
    expect(html).toContain("--dx:");
  });
});
