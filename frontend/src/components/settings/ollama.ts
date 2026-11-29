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
  { name: "qwen3:8b", label: "Qwen3 8B", size: "5.2 GB", note: "Best balance of quality and speed", recommended: true },
  { name: "qwen3:4b", label: "Qwen3 4B", size: "2.5 GB", note: "Lighter, for smaller machines" },
  { name: "gpt-oss:20b", label: "GPT-OSS 20B", size: "14 GB", note: "Stronger, needs plenty of memory" },
];

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "::1"]);

function clean(url: string): string {
  let s = (url ?? "").trim().toLowerCase().replace(/\/$/, "");
  if (s && !s.includes("://")) s = `http://${s}`;
  if (s.endsWith("/api")) s = s.slice(0, -4);
  return s.replace(/\/$/, "");
}

function hostnameOf(parsed: URL): string {
  // WHATWG keeps the brackets on IPv6 hosts.
  return parsed.hostname.replace(/^\[|\]$/g, "");
}

export function normalizeOllamaBase(url: string): string {
  const cleaned = clean(url);
  if (!cleaned) return DEFAULT_OLLAMA_BASE;
  try {
    const parsed = new URL(cleaned);
    if (LOCAL_HOSTS.has(hostnameOf(parsed))) {
      const scheme = parsed.protocol.replace(/:$/, "");
      return `${scheme}://localhost${parsed.port ? `:${parsed.port}` : ""}`;
    }
  } catch {
    // fall through: never throw
  }
  return cleaned;
}

export function isOllamaCloud(url: string): boolean {
  try {
    const host = hostnameOf(new URL(clean(url)));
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
    tagLabel = /^\d+(\.\d+)?[bm]$/i.test(tag) ? tag.toUpperCase() : tag;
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
