// A saved API key is only sent to the endpoint it was saved with. The backend enforces this
// (reusable_saved_key in backend/shared/llm_profile_store.py); these helpers let the form say so first.
// Ollama has its own address rules in ollama.ts.

export const REENTER_KEY_MESSAGE =
  "The endpoint changed, so enter the API key again. A saved key is only sent to the endpoint it was saved for.";

/**
 * The same comparison key as the backend's _address_key for non-Ollama providers. They agree on ASCII; exotic
 * Unicode whitespace or case can differ, which only changes the hint. The backend decides.
 */
function endpointKey(base: string | undefined): string {
  return (base ?? "").trim().replace(/\/+$/, "").toLowerCase();
}

export function savedKeyApplies(savedApiBase: string | undefined, apiBase: string): boolean {
  return endpointKey(savedApiBase) === endpointKey(apiBase);
}

export function apiKeyPlaceholder(args: { hasSavedKey: boolean; savedApiBase?: string; apiBase: string }): string {
  if (!args.hasSavedKey) return "Paste API key";
  return savedKeyApplies(args.savedApiBase, args.apiBase)
    ? "Saved — leave blank to keep it"
    : "Enter the key again for this address";
}

/** Why Connect can't go ahead yet, or null. Only a required key saved for another endpoint stops it. */
export function keyNeededBeforeConnect(args: {
  hasSavedKey: boolean;
  savedApiBase?: string;
  apiBase: string;
  typedKey: string;
  keyOptional: boolean;
}): string | null {
  if (args.typedKey.trim() || args.keyOptional || !args.hasSavedKey) return null;
  return savedKeyApplies(args.savedApiBase, args.apiBase) ? null : REENTER_KEY_MESSAGE;
}

export const SAVED_KEY_NOT_SENT_NOTE =
  "The saved key isn't sent to a new endpoint. If this endpoint needs a key, enter it above.";

/** A failed test at a new endpoint went out without the saved key; say so, or the error reads as a bad key. */
export function withSavedKeyNote(
  message: string,
  args: { hasSavedKey: boolean; savedApiBase?: string; apiBase: string; typedKey: string },
): string {
  if (args.typedKey.trim() || !args.hasSavedKey || savedKeyApplies(args.savedApiBase, args.apiBase)) return message;
  return `${message} ${SAVED_KEY_NOT_SENT_NOTE}`;
}
