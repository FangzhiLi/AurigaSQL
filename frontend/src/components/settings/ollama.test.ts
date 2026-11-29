import { describe, expect, it } from "vitest";
import {
  DEFAULT_OLLAMA_BASE,
  OLLAMA_CLOUD_BASE,
  RECOMMENDED_OLLAMA_MODELS,
  connectBlockReason,
  firstToolModel,
  formatSize,
  isLatestProbe,
  isOllamaCloud,
  modeForBase,
  normalizeOllamaBase,
  ollamaProfileLabel,
  ollamaSaveNeedsTest,
  pickDefaultOllamaModel,
  savedKeyReusable,
  type OllamaModel,
} from "./ollama";

const m = (name: string, tools: boolean | null, remote = false): OllamaModel => ({ name, size_bytes: 0, tools, remote });

describe("normalizeOllamaBase variants", () => {
  it("collapses local spellings", () => {
    expect(normalizeOllamaBase("")).toBe(DEFAULT_OLLAMA_BASE);
    expect(normalizeOllamaBase("  ")).toBe(DEFAULT_OLLAMA_BASE);
    expect(normalizeOllamaBase("http://127.0.0.1:11434")).toBe("http://localhost:11434");
    expect(normalizeOllamaBase("HTTP://LocalHost:11434/")).toBe("http://localhost:11434");
    expect(normalizeOllamaBase("localhost:11434/api/")).toBe("http://localhost:11434");
    expect(normalizeOllamaBase("http://[::1]:11434")).toBe("http://localhost:11434");
    expect(normalizeOllamaBase("https://127.0.0.1")).toBe("https://localhost");
  });
  it("leaves remote hosts alone and never throws", () => {
    expect(normalizeOllamaBase("http://192.168.1.5:11434/")).toBe("http://192.168.1.5:11434");
    expect(normalizeOllamaBase("https://Ollama.com/api")).toBe("https://ollama.com");
    expect(() => normalizeOllamaBase("http://[bad")).not.toThrow();
  });
  it("detects cloud", () => {
    expect(isOllamaCloud("https://ollama.com")).toBe(true);
    expect(isOllamaCloud("HTTPS://www.Ollama.com/api/")).toBe(true);
    expect(isOllamaCloud("ollama.com")).toBe(true);
    expect(isOllamaCloud("https://notollama.com")).toBe(false);
    expect(isOllamaCloud("http://[bad")).toBe(false);
    expect(isOllamaCloud("")).toBe(false);
    expect(OLLAMA_CLOUD_BASE).toBe("https://ollama.com");
  });
});

// Expected values are the backend's (shared/ollama.py) outputs for the same inputs.
describe("backend parity (urlsplit semantics)", () => {
  const normalizeCases: Array<[string, string]> = [
    ["http://localhost:80", "http://localhost:80"],
    ["https://localhost:443", "https://localhost:443"],
    ["http://127.0.0.1:0", "http://localhost"],
    ["http://127.1:11434", "http://127.1:11434"],
    ["http://2130706433:11434", "http://2130706433:11434"],
    ["http://[0:0:0:0:0:0:0:1]:11434", "http://[0:0:0:0:0:0:0:1]:11434"],
    ["http://%6cocalhost:11434", "http://%6cocalhost:11434"],
    ["http://ollama.com\\@evil.test", "http://ollama.com\\@evil.test"],
    ["https://ollama.com\\x", "https://ollama.com\\x"],
    ["http://h:1//", "http://h:1"],
    ["localhost:", "http://localhost"],
    ["localhost:abc", "http://localhost:abc"],
    ["http://127.0.0.1:99999", "http://127.0.0.1:99999"],
    ["http://[::1", "http://[::1"],
    ["http://u:p@localhost:5", "http://localhost:5"],
    ["http://localhost?x", "http://localhost"],
    ["http://[::1]x:5", "http://[::1]x:5"],
    [":[::1[::1]@127.0.0.1", "http://:[::1[::1]@127.0.0.1"],
    ["www.ollama.com:https://", "http://www.ollama.com:https:"],
  ];
  it.each(normalizeCases)("normalize %s", (input, expected) => {
    expect(normalizeOllamaBase(input)).toBe(expected);
  });
  const cloudCases: Array<[string, boolean]> = [
    ["http://ollama.com\\@evil.test", false],
    ["https://ollama.com\\x", false],
    ["https://ollama.com.evil.test", false],
    ["https://ollama.com", true],
    ["www.ollama.com:https://", true],
    ["u:p@abc[::1]abcu:p@www.ollama.com", false],
  ];
  it.each(cloudCases)("isOllamaCloud %s", (input, expected) => {
    expect(isOllamaCloud(input)).toBe(expected);
  });
});

describe("modeForBase", () => {
  it("maps bases to modes", () => {
    expect(modeForBase("https://ollama.com/")).toBe("cloud");
    expect(modeForBase("http://127.0.0.1:11434")).toBe("local");
    expect(modeForBase("")).toBe("local");
  });
});

describe("recommended models", () => {
  it("lists the three fixed models", () => {
    expect(RECOMMENDED_OLLAMA_MODELS.map((r) => [r.name, r.size, !!r.recommended])).toEqual([
      ["qwen3:8b", "5.2 GB", true],
      ["qwen3:4b", "2.5 GB", false],
      ["gpt-oss:20b", "14 GB", false],
    ]);
  });
});

describe("pickDefaultOllamaModel prefers local tool models", () => {
  it("skips remote and unknown when a local tool model exists", () => {
    const models = [m("a:cloud", true, true), m("b", null), m("c", true)];
    expect(pickDefaultOllamaModel(models)).toBe("c");
  });
  it("falls back to the first non-false model", () => {
    expect(pickDefaultOllamaModel([m("a", false), m("b", true, true), m("c", null)])).toBe("b");
  });
  it("falls back", () => {
    expect(pickDefaultOllamaModel([m("a", null), m("b", null)])).toBe("a");
    expect(pickDefaultOllamaModel([m("a", false), m("b", false)])).toBeNull();
    expect(pickDefaultOllamaModel([])).toBeNull();
  });
});

describe("firstToolModel", () => {
  it("returns the first model with tools !== false", () => {
    expect(firstToolModel([m("a", false), m("b", null), m("c", true)])?.name).toBe("b");
    expect(firstToolModel([m("a", false)])).toBeUndefined();
  });
});

describe("connectBlockReason null tools", () => {
  it("blocks only a known no-tools model", () => {
    expect(connectBlockReason(m("qwen3:8b", null))).toBeNull();
    expect(connectBlockReason(m("qwen3:8b", true))).toBeNull();
    expect(connectBlockReason(undefined)).toBeNull();
    expect(connectBlockReason(m("gemma:2b", false))).toBe("Gemma 2B can't use tools");
  });
});

describe("ollamaProfileLabel", () => {
  it("formats common names", () => {
    expect(ollamaProfileLabel("qwen3:8b", "local")).toBe("Qwen3 8B");
    expect(ollamaProfileLabel("llama3.1:latest", "local")).toBe("Llama3.1");
    expect(ollamaProfileLabel("gpt-oss:20b", "local")).toBe("Gpt Oss 20B");
    expect(ollamaProfileLabel("qwen3:0.6b", "local")).toBe("Qwen3 0.6B");
    expect(ollamaProfileLabel("qwen3:8b", "cloud")).toBe("Qwen3 8B (Cloud)");
  });
  it("ollamaProfileLabel odd names", () => {
    const odd = ollamaProfileLabel("hf.co/bartowski/Qwen3-8B-GGUF:Q4_K_M", "local");
    expect(odd).toBe("Qwen3 8B GGUF Q4_K_M");
    expect(ollamaProfileLabel("library/qwen3:latest", "local")).toBe("Qwen3");
    expect(ollamaProfileLabel("library/qwen3:latest", "cloud")).toBe("Qwen3 (Cloud)");
    expect(ollamaProfileLabel("", "local")).not.toBe("");
    expect(ollamaProfileLabel("a/", "local")).toBe("a/");
  });
});

describe("formatSize", () => {
  it("formats GB and MB", () => {
    expect(formatSize(5.2e9)).toBe("5.2 GB");
    expect(formatSize(1e9)).toBe("1.0 GB");
    expect(formatSize(522e6)).toBe("522 MB");
    expect(formatSize(0)).toBe("");
    expect(formatSize(-5)).toBe("");
    expect(formatSize(Number.NaN)).toBe("");
  });
});

describe("savedKeyReusable", () => {
  it("compares normalized bases", () => {
    expect(savedKeyReusable("http://127.0.0.1:11434", "localhost:11434/")).toBe(true);
    expect(savedKeyReusable("https://ollama.com", "https://OLLAMA.com/api/")).toBe(true);
    expect(savedKeyReusable("https://ollama.com", "http://localhost:11434")).toBe(false);
    expect(savedKeyReusable("http://a:11434", "http://b:11434")).toBe(false);
  });
});

describe("ollamaSaveNeedsTest", () => {
  const saved = { model: "ollama_chat/qwen3:8b", api_base: "http://localhost:11434" };
  it("is false only when nothing connection-relevant changed", () => {
    expect(ollamaSaveNeedsTest(saved, { ...saved, api_base: "http://127.0.0.1:11434/", apiKeyEntered: false })).toBe(false);
    expect(ollamaSaveNeedsTest(saved, { ...saved, model: "ollama_chat/qwen3:4b", apiKeyEntered: false })).toBe(true);
    expect(ollamaSaveNeedsTest(saved, { ...saved, api_base: "https://ollama.com", apiKeyEntered: false })).toBe(true);
    expect(ollamaSaveNeedsTest(saved, { ...saved, apiKeyEntered: true })).toBe(true);
  });
});

describe("isLatestProbe", () => {
  it("accepts only the newest sequence number", () => {
    expect(isLatestProbe(3, 3)).toBe(true);
    expect(isLatestProbe(2, 3)).toBe(false);
  });
});
