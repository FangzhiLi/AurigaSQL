/**
 * Tracks whether an async request started from a form draft is still the latest one.
 *
 * Every edit bumps `revision.current`, so a slow response for an older draft can be
 * dropped. When the request itself bumps the revision (for example by writing its
 * result into the form), it calls `claim()` so it still counts as current and can
 * clear its own busy state.
 */
export function draftRequest(revision: { current: number }) {
  let owned = revision.current;
  return {
    isCurrent: () => revision.current === owned,
    claim: () => {
      owned = revision.current;
    },
  };
}
