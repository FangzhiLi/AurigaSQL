// Pure Ollama setup rules shared by the settings panel. No React or DOM imports, so it runs under node vitest.
// The address rules mirror backend/shared/ollama.py exactly.

export const DEFAULT_OLLAMA_BASE = "http://localhost:11434";
export const OLLAMA_CLOUD_BASE = "https://ollama.com";

export type OllamaModel = { name: string; size_bytes: number; tools: boolean | null; remote: boolean };
export type OllamaMode = "local" | "cloud";

export const RECOMMENDED_OLLAMA_MODELS: Array<{
  name: string;
  label: string;
  size: string;
  note: string;
  recommended?: boolean;
}> = [
  { name: "qwen3:8b", label: "Qwen3 8B", size: "5.2 GB", note: "Good balance of speed and accuracy", recommended: true },
  { name: "qwen3:4b-instruct", label: "Qwen3 4B Instruct", size: "2.5 GB", note: "Faster on laptops, less accurate" },
  { name: "gpt-oss:20b", label: "GPT-OSS 20B", size: "14 GB", note: "Best answers, needs 16 GB+ memory" },
];

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "::1"]);

function clean(url: string): string {
  let s = (url ?? "").trim().toLowerCase().replace(/\/+$/, "");
  if (s && !s.includes("://")) s = `http://${s}`;
  if (s.endsWith("/api")) s = s.slice(0, -4);
  return s.replace(/\/+$/, "");
}

type Split = { scheme: string; hostname: string; portText: string; path: string };

const HEX_GROUP = /^[0-9a-f]{1,4}$/i;

function isIPv4(text: string): boolean {
  const octets = text.split(".");
  return octets.length === 4 && octets.every((o) => /^(0|[1-9][0-9]{0,2})$/.test(o) && Number(o) <= 255);
}

// Mirrors ipaddress.ip_address(): true for a valid IPv4 or IPv6 literal (IPv6 may carry a %scope).
function isIpLiteral(text: string): { ok: boolean; v4: boolean } {
  if (isIPv4(text)) return { ok: true, v4: true };
  const [addr, sep, scope] = (() => {
    const i = text.indexOf("%");
    return i === -1 ? [text, "", ""] : [text.slice(0, i), "%", text.slice(i + 1)];
  })();
  if (sep && (!scope || scope.includes("%"))) return { ok: false, v4: false };
  const parts = addr.split(":");
  if (parts.length < 3) return { ok: false, v4: false };
  if (parts[parts.length - 1].includes(".")) {
    if (!isIPv4(parts[parts.length - 1])) return { ok: false, v4: false };
    parts.pop();
    parts.push("0", "0");
  }
  if (parts.length > 9) return { ok: false, v4: false };
  let skip = -1;
  for (let i = 1; i < parts.length - 1; i++) {
    if (parts[i] === "") {
      if (skip !== -1) return { ok: false, v4: false };
      skip = i;
    }
  }
  if (skip !== -1) {
    let hi = skip;
    let lo = parts.length - skip - 1;
    if (!parts[0] && --hi) return { ok: false, v4: false };
    if (!parts[parts.length - 1] && --lo) return { ok: false, v4: false };
    if (8 - (hi + lo) < 1) return { ok: false, v4: false };
  } else if (parts.length !== 8 || !parts[0] || !parts[parts.length - 1]) {
    return { ok: false, v4: false };
  }
  const groups = parts.filter((g, i) => !(g === "" && skip !== -1 && (i === 0 || i === parts.length - 1 || i === skip)));
  return { ok: groups.every((g) => HEX_GROUP.test(g)), v4: false };
}

function checkBracketedHost(hostname: string): void {
  if (hostname.startsWith("v")) {
    if (!/^v[a-f0-9]+\..+$/i.test(hostname)) throw new Error("IPvFuture address is invalid");
    return;
  }
  const ip = isIpLiteral(hostname);
  if (!ip.ok || ip.v4) throw new Error("Invalid bracketed host");
}

// Mirrors Python's urlsplit (scheme, hostname, port) for the cleaned string, including the ValueErrors it
// raises (bad brackets, bad port). No percent-decoding, no IPv4 canonicalisation, backslash is an ordinary
// character. ASCII inputs only: urlsplit's NFKC netloc check is not mirrored.
function split(input: string): Split {
  let url = input.replace(/[\t\r\n]/g, "");
  let scheme = "";
  const colon = url.indexOf(":");
  if (colon > 0 && /^[a-zA-Z]/.test(url) && /^[a-zA-Z0-9+.-]*$/.test(url.slice(0, colon))) {
    scheme = url.slice(0, colon).toLowerCase();
    url = url.slice(colon + 1);
  }
  let netloc = "";
  let rest = url;
  if (url.startsWith("//")) {
    const end = url.slice(2).search(/[/?#]/);
    netloc = end === -1 ? url.slice(2) : url.slice(2, 2 + end);
    rest = url.slice(2 + netloc.length);
    if (netloc.includes("[") !== netloc.includes("]")) throw new Error("Invalid IPv6 URL");
    if (netloc.includes("[")) {
      const info = netloc.slice(netloc.lastIndexOf("@") + 1);
      const open = info.indexOf("[");
      let host: string;
      if (open !== -1) {
        if (open > 0) throw new Error("Invalid IPv6 URL");
        const bracketed = info.slice(1);
        const close = bracketed.indexOf("]");
        host = close === -1 ? bracketed : bracketed.slice(0, close);
        const after = close === -1 ? "" : bracketed.slice(close + 1);
        if (after && !after.startsWith(":")) throw new Error("Invalid IPv6 URL");
      } else {
        const i = info.indexOf(":");
        host = i === -1 ? info : info.slice(0, i);
      }
      checkBracketedHost(host);
    }
  }

  const hostinfo = netloc.slice(netloc.lastIndexOf("@") + 1);
  let hostname: string;
  let portText: string;
  const open = hostinfo.indexOf("[");
  if (open !== -1) {
    const bracketed = hostinfo.slice(open + 1);
    const close = bracketed.indexOf("]");
    hostname = close === -1 ? bracketed : bracketed.slice(0, close);
    const after = close === -1 ? "" : bracketed.slice(close + 1);
    const c = after.indexOf(":");
    portText = c === -1 ? "" : after.slice(c + 1);
  } else {
    const i = hostinfo.indexOf(":");
    hostname = i === -1 ? hostinfo : hostinfo.slice(0, i);
    portText = i === -1 ? "" : hostinfo.slice(i + 1);
  }
  const pct = hostname.indexOf("%");
  const lowered = pct === -1 ? hostname.toLowerCase() : hostname.slice(0, pct).toLowerCase() + hostname.slice(pct);
  const pathEnd = rest.search(/[?#]/);
  return { scheme, hostname: lowered, portText, path: pathEnd === -1 ? rest : rest.slice(0, pathEnd) };
}

/**
 * The base to send requests to: the address as typed (case, path, userinfo, port, host all kept), minus
 * surrounding whitespace, trailing "/" and a trailing "/api", with "http://" added when no scheme is given.
 * Mirrors backend ollama_transport_base. Chat, the probe and the preload all send requests to this base, so the saved value is already clean.
 */
export function ollamaTransportBase(url: string): string {
  let s = (url ?? "").trim().replace(/\/+$/, "");
  if (s.toLowerCase().endsWith("/api")) s = s.slice(0, -4);
  s = s.replace(/\/+$/, "");
  if (!s) return DEFAULT_OLLAMA_BASE;
  return s.includes("://") ? s : `http://${s}`;
}

/**
 * A comparison key for two addresses (mode detection, key reuse). Never send requests to it; use
 * ollamaTransportBase. Lower-cased; local hosts become "localhost" and www.ollama.com becomes ollama.com,
 * keeping port and path.
 */
export function normalizeOllamaBase(url: string): string {
  const cleaned = clean(url);
  if (!cleaned) return DEFAULT_OLLAMA_BASE;
  try {
    const parts = split(cleaned);
    const host = LOCAL_HOSTS.has(parts.hostname) ? "localhost" : parts.hostname === "www.ollama.com" ? "ollama.com" : "";
    if (host) {
      // Python validates the port lazily (.port), so only these hosts reach this check.
      let port = 0;
      if (parts.portText) {
        if (!/^[0-9]+$/.test(parts.portText)) throw new Error("Port could not be cast to integer value");
        port = Number(parts.portText);
        if (port > 65535) throw new Error("Port out of range 0-65535");
      }
      return `${parts.scheme || "http"}://${host}${port ? `:${port}` : ""}${parts.path.replace(/\/+$/, "")}`;
    }
  } catch {
    // fall through: never throw
  }
  return cleaned;
}

export function isOllamaCloud(url: string): boolean {
  try {
    const host = split(clean(url)).hostname;
    return host === "ollama.com" || host === "www.ollama.com";
  } catch {
    return false;
  }
}

export function modeForBase(apiBase: string): OllamaMode {
  return isOllamaCloud(apiBase) ? "cloud" : "local";
}

export function firstToolModel(models: OllamaModel[]): OllamaModel | undefined {
  return models.find((model) => model.tools !== false);
}

export function pickDefaultOllamaModel(models: OllamaModel[]): string | null {
  const local = models.find((model) => model.tools === true && !model.remote);
  return (local ?? firstToolModel(models))?.name ?? null;
}

export function connectBlockReason(model: OllamaModel | undefined): string | null {
  if (!model || model.tools !== false) return null;
  return `${ollamaProfileLabel(model.name, "local")} can't use tools`;
}

export function ollamaProfileLabel(name: string, mode: OllamaMode): string {
  const raw = name ?? "";
  const tail = raw.slice(raw.lastIndexOf("/") + 1);
  const colon = tail.indexOf(":");
  const family = colon === -1 ? tail : tail.slice(0, colon);
  const tag = colon === -1 ? "" : tail.slice(colon + 1);

  const familyLabel = family
    .replace(/[-_]/g, " ")
    .split(/\s+/)
    .filter(Boolean)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");

  let tagLabel = "";
  if (tag && tag.toLowerCase() !== "latest") {
    const [size, ...rest] = tag.split("-");
    if (/^\d+(\.\d+)?[bm]$/i.test(size)) {
      // A size tag followed by -word parts reads "4B Instruct"; other parts stay as they are.
      tagLabel = [size.toUpperCase(), ...rest.map((w) => (/^[a-z]+$/i.test(w) ? w.charAt(0).toUpperCase() + w.slice(1) : w))].join(" ");
    } else {
      tagLabel = tag;
    }
  }

  let label = [familyLabel, tagLabel].filter(Boolean).join(" ") || raw.trim() || "Ollama model";
  if (mode === "cloud") label += " (Cloud)";
  return label;
}

export function formatSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  return `${Math.round(bytes / 1e6)} MB`;
}

export function savedKeyReusable(savedBase: string, currentBase: string): boolean {
  return normalizeOllamaBase(savedBase) === normalizeOllamaBase(currentBase);
}

export function ollamaSaveNeedsTest(
  saved: { model: string; api_base: string },
  next: { model: string; api_base: string; apiKeyEntered: boolean },
): boolean {
  return (
    next.apiKeyEntered ||
    saved.model !== next.model ||
    normalizeOllamaBase(saved.api_base) !== normalizeOllamaBase(next.api_base)
  );
}

export function isLatestProbe(seq: number, latest: number): boolean {
  return seq === latest;
}

// The backend preloads a local model before the draft test and can take up to 130 s; leave headroom.
export const OLLAMA_LOCAL_TEST_TIMEOUT_MS = 140000;
// A Cloud draft test may take 45 s x 2 tries on the backend; the default 30 s would give up first.
export const OLLAMA_CLOUD_TEST_TIMEOUT_MS = 100000;

/** The endpoint a mode switch lands on: back to local restores a saved local endpoint, if any. */
export function baseForMode(mode: OllamaMode, savedApiBase: string | undefined): string {
  if (mode === "cloud") return OLLAMA_CLOUD_BASE;
  return savedApiBase?.trim() && modeForBase(savedApiBase) === "local" ? savedApiBase : DEFAULT_OLLAMA_BASE;
}

/** The API key field's placeholder. "Enter the key again" only when a saved key exists for another address. */
export function ollamaKeyPlaceholder(args: {
  mode: OllamaMode;
  editing: boolean;
  hasSavedKey: boolean;
  savedApiBase?: string;
  apiBase: string;
}): string {
  const current = args.mode === "cloud" ? OLLAMA_CLOUD_BASE : args.apiBase;
  const keyElsewhere = args.editing && args.hasSavedKey && args.savedApiBase !== undefined;
  const sameAddress = keyElsewhere && savedKeyReusable(args.savedApiBase!, current);
  if (args.mode === "cloud") {
    if (sameAddress) return "Saved — leave blank to keep it";
    return keyElsewhere ? "Enter the key again for this address" : "Paste your Ollama API key";
  }
  return keyElsewhere && !sameAddress ? "Enter the key again for this address" : "Only if your Ollama server needs one";
}

/**
 * The typed key to send with a local probe. While the endpoint field is being edited, the debounced probes
 * of half-typed hosts go out without it; once the field blurs the probe reruns with the key.
 */
export function localProbeKey(typedKey: string, endpointEditing: boolean): string {
  return endpointEditing ? "" : typedKey.trim();
}

export const OLLAMA_PROBE_FAILED_MESSAGE = "Couldn't check Ollama right now. Try again.";

/** What to show when the probe request itself fails in the browser (timeout, network); nothing for an abort. */
export function probeErrorMessage(aborted: boolean): string | null {
  return aborted ? null : OLLAMA_PROBE_FAILED_MESSAGE;
}

export type LocalProbeView = "looking" | "not-running" | "unreachable" | "list-failed" | "no-models" | "models";

/** Which local-mode body to show for a probe result. A reachable Ollama with a message failed to list models. */
export function localProbeView(
  result: { reachable: boolean; models: OllamaModel[]; message: string } | null,
  isDefaultBase: boolean,
): LocalProbeView {
  if (!result) return "looking";
  if (!result.reachable) return isDefaultBase ? "not-running" : "unreachable";
  if (result.models.length > 0) return "models";
  return result.message ? "list-failed" : "no-models";
}

/** The Ollama model name without the litellm prefix: "ollama_chat/qwen3:8b" -> "qwen3:8b". */
export function ollamaModelName(model: string): string {
  return (model ?? "").replace(/^ollama(_chat)?\//, "");
}

/**
 * The model to select once a probe has listed `models`. A current model that is listed, or that is
 * the saved one, stays put (opening an edit must not change it); anything else gets the default pick.
 */
export function reconcileOllamaModel(current: string, saved: string | undefined, models: OllamaModel[]): string {
  if (current && models.some((model) => model.name === ollamaModelName(current))) return current;
  if (current && saved && current === saved) return current;
  const pick = pickDefaultOllamaModel(models);
  return pick ? `ollama_chat/${pick}` : "";
}

/**
 * The Display name field's starting text when editing: empty when the saved label is just the
 * automatic one, so the placeholder shows the live label and the field always equals what is saved.
 */
export function initialOllamaLabelInput(savedLabel: string, savedModelName: string, mode: OllamaMode): string {
  return savedLabel.trim() === ollamaProfileLabel(savedModelName, mode) ? "" : savedLabel;
}

export type OllamaSavePlan = {
  label: string;
  model: string;
  apiBase: string;
  /** Trimmed key, for the draft test and for a create. */
  apiKey: string;
  runTest: boolean;
  testTimeoutMs: number;
  /** api_key for an update: "" clears the saved key, undefined keeps it. */
  updateApiKey: string | undefined;
};

/** What to send when saving an Ollama profile. `saved` is the profile being edited, null for a create. */
export function planOllamaSave(
  next: { mode: OllamaMode; apiBase: string; apiKey: string; model: string; typedLabel: string },
  saved: { model: string; api_base: string } | null,
): OllamaSavePlan {
  const model = next.model.trim();
  const apiBase = next.mode === "cloud" ? OLLAMA_CLOUD_BASE : ollamaTransportBase(next.apiBase);
  const apiKey = next.apiKey.trim();
  const autoLabel = ollamaProfileLabel(ollamaModelName(model), next.mode);
  // What the Display name field shows is what gets saved; an empty field means the automatic label.
  const label = next.typedLabel.trim() || autoLabel;
  const leftCloud = saved !== null && modeForBase(saved.api_base) === "cloud" && next.mode === "local";
  return {
    label,
    model,
    apiBase,
    apiKey,
    runTest: saved === null || ollamaSaveNeedsTest(saved, { model, api_base: apiBase, apiKeyEntered: apiKey !== "" }),
    testTimeoutMs: next.mode === "local" ? OLLAMA_LOCAL_TEST_TIMEOUT_MS : OLLAMA_CLOUD_TEST_TIMEOUT_MS,
    updateApiKey: apiKey || (leftCloud ? "" : undefined),
  };
}
