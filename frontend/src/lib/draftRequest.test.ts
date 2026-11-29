import { describe, expect, it } from "vitest";
import { draftRequest } from "./draftRequest";

describe("draftRequest", () => {
  it("is current until the draft revision moves", () => {
    const revision = { current: 3 };
    const request = draftRequest(revision);

    expect(request.isCurrent()).toBe(true);
    revision.current += 1; // the user edited the form while the request was in flight
    expect(request.isCurrent()).toBe(false);
  });

  it("stays current after the request bumps the revision itself and claims it", () => {
    // Mirrors importBrowserFile(): applying the uploaded path invalidates the draft,
    // but the upload that did so must still be allowed to clear its own busy state.
    const revision = { current: 0 };
    const request = draftRequest(revision);

    revision.current += 1; // applySelectedPath() -> invalidateDraftResults()
    request.claim();

    expect(request.isCurrent()).toBe(true);
  });

  it("does not let a claim hide a later edit", () => {
    const revision = { current: 0 };
    const request = draftRequest(revision);

    revision.current += 1;
    request.claim();
    revision.current += 1; // a newer edit after the claim

    expect(request.isCurrent()).toBe(false);
  });
});
