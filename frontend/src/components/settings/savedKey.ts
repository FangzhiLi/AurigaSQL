// A saved API key is only sent to the endpoint it was saved with. The backend enforces this
// (reusable_saved_key in backend/shared/llm_profile_store.py); these helpers let the form say so first.
// Ollama has its own address rules in ollama.ts.

export const REENTER_KEY_MESSAGE = "Enter your API key for the new endpoint.";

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
    : "Enter API key";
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

export const NEW_ENDPOINT_NEEDS_KEY_MESSAGE = "This endpoint needs an API key. Enter it above.";

// The backend's wording for a rejected key (friendly_llm_error in backend/shared/llm_compat.py).
const KEY_REJECTED = / rejected the API key\./;

/**
 * The error to show for a failed connection test. A new endpoint that rejected a test sent without the saved key
 * just needs a key; "rejected the API key" would read as if the user's key were wrong. Other failures pass through.
 */
export function newEndpointError(
  failure: string,
  backendMessage: string,
  args: { hasSavedKey: boolean; savedApiBase?: string; apiBase: string; typedKey: string },
): string {
  const sentWithoutSavedKey =
    !args.typedKey.trim() && args.hasSavedKey && !savedKeyApplies(args.savedApiBase, args.apiBase);
  return sentWithoutSavedKey && KEY_REJECTED.test(backendMessage) ? NEW_ENDPOINT_NEEDS_KEY_MESSAGE : failure;
}
