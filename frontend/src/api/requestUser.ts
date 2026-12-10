let signedInAs: string | null = null;
let onSignedOut: (() => void) | null = null;

/** The user this tab belongs to. Requests name them, so the server refuses the tab once another
 *  one in this browser signs in as someone else. `signedOut` runs when the server refuses. */
export function setRequestUser(userId: string | null, signedOut: (() => void) | null = null) {
  signedInAs = userId;
  onSignedOut = signedOut;
}

export function requestUser(): string | null {
  return signedInAs;
}

/** Add to every request that doesn't go through jsonFetch. */
export function userHeaders(): Record<string, string> {
  return signedInAs ? { "X-AurigaSQL-User": signedInAs } : {};
}

/** Call with every failed response that doesn't go through jsonFetch. */
export function noteFailedResponse(status: number) {
  if (status === 401 && signedInAs) onSignedOut?.();
}
