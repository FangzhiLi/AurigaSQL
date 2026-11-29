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
  OLLAMA_CLOUD_TEST_TIMEOUT_MS,
  OLLAMA_LOCAL_TEST_TIMEOUT_MS,
  OLLAMA_PROBE_FAILED_MESSAGE,
  baseForMode,
  localProbeKey,
  localProbeView,
  normalizeOllamaBase,
  ollamaKeyPlaceholder,
  ollamaTransportBase,
  probeErrorMessage,
  initialOllamaLabelInput,
  ollamaModelName,
  ollamaProfileLabel,
  ollamaSaveNeedsTest,
  pickDefaultOllamaModel,
  planOllamaSave,
  reconcileOllamaModel,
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
    // Local hosts keep their (lower-cased) path; www.ollama.com folds to ollama.com.
    ["http://localhost/?x", "http://localhost"],
    ["http://u:p@www.ollama.com:8/X/api", "http://ollama.com:8/x"],
    ["https://www.ollama.com#f", "https://ollama.com"],
    ["http://localhost:3000/a/b?q#f", "http://localhost:3000/a/b"],
    ["http://localhost:3000/a\\b", "http://localhost:3000/a\\b"],
    ["localhost/api/x/", "http://localhost/api/x"],
    ["http://localhost:3000//ollama", "http://localhost:3000//ollama"],
    ["http://localhost:3000/ollama//?q", "http://localhost:3000/ollama"],
    ["http://127.0.0.1:3000/ollama", "http://localhost:3000/ollama"],
    ["https://www.ollama.com.evil.test", "https://www.ollama.com.evil.test"],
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

describe("ollamaTransportBase", () => {
  // Expected values are the backend's ollama_transport_base outputs for the same inputs.
  const cases: Array<[string, string]> = [
    ["http://localhost:3000/ollama", "http://localhost:3000/ollama"],
    ["https://gpu.example/Ollama", "https://gpu.example/Ollama"],
    ["  https://gpu.example/Ollama/API/  ", "https://gpu.example/Ollama"],
    ["http://127.0.0.1:11434//", "http://127.0.0.1:11434"],
    ["http://u:p@GPU-Box:8080/Proxy/api", "http://u:p@GPU-Box:8080/Proxy"],
    ["gpu-box:11434", "http://gpu-box:11434"],
    ["HTTP://LocalHost:11434/api/", "HTTP://LocalHost:11434"],
    ["", DEFAULT_OLLAMA_BASE],
    ["  /api/ ", DEFAULT_OLLAMA_BASE],
  ];
  it.each(cases)("transport %s", (input, expected) => {
    expect(ollamaTransportBase(input)).toBe(expected);
  });
});

describe("normalizeOllamaBase keeps local paths and folds www", () => {
  it("keeps the path of a local host", () => {
    expect(normalizeOllamaBase("http://127.0.0.1:3000/ollama")).toBe("http://localhost:3000/ollama");
    expect(normalizeOllamaBase("http://[::1]:3000/Ollama/api/")).toBe("http://localhost:3000/ollama");
    expect(normalizeOllamaBase("http://localhost:3000/ollama?x=1")).toBe("http://localhost:3000/ollama");
    expect(normalizeOllamaBase("http://localhost:3000/ollama")).not.toBe(normalizeOllamaBase("http://localhost:3000"));
  });
  it("treats www.ollama.com as ollama.com", () => {
    expect(normalizeOllamaBase("https://www.ollama.com")).toBe("https://ollama.com");
    expect(normalizeOllamaBase("https://WWW.Ollama.com/api/")).toBe("https://ollama.com");
    expect(normalizeOllamaBase("www.ollama.com")).toBe(normalizeOllamaBase("ollama.com"));
    expect(savedKeyReusable("https://www.ollama.com", OLLAMA_CLOUD_BASE)).toBe(true);
  });
  it("reuses a key for 127.0.0.1 vs localhost with the same path only", () => {
    expect(savedKeyReusable("http://127.0.0.1:3000/ollama", "http://localhost:3000/ollama/")).toBe(true);
    expect(savedKeyReusable("http://127.0.0.1:3000/ollama", "http://localhost:3000")).toBe(false);
  });
});

describe("baseForMode", () => {
  it("restores the saved local endpoint when switching back to local", () => {
    expect(baseForMode("local", "http://gpu-box:11434")).toBe("http://gpu-box:11434");
    expect(baseForMode("local", "https://ollama.com")).toBe(DEFAULT_OLLAMA_BASE);
    expect(baseForMode("local", undefined)).toBe(DEFAULT_OLLAMA_BASE);
    expect(baseForMode("local", "")).toBe(DEFAULT_OLLAMA_BASE);
    expect(baseForMode("cloud", "http://gpu-box:11434")).toBe(OLLAMA_CLOUD_BASE);
    expect(baseForMode("cloud", undefined)).toBe(OLLAMA_CLOUD_BASE);
  });
});

describe("ollamaKeyPlaceholder", () => {
  const edit = { editing: true, hasSavedKey: true, savedApiBase: "http://gpu-box:11434" };
  it("asks for the key again only when a saved key exists and the address changed", () => {
    expect(ollamaKeyPlaceholder({ ...edit, mode: "local", apiBase: "http://other:11434" })).toBe("Enter the key again for this address");
    expect(ollamaKeyPlaceholder({ ...edit, hasSavedKey: false, mode: "local", apiBase: "http://other:11434" })).toBe(
      "Only if your Ollama server needs one",
    );
    expect(ollamaKeyPlaceholder({ ...edit, mode: "local", apiBase: "http://GPU-box:11434/" })).toBe("Only if your Ollama server needs one");
    expect(ollamaKeyPlaceholder({ editing: false, hasSavedKey: false, mode: "local", apiBase: "http://x:1" })).toBe(
      "Only if your Ollama server needs one",
    );
  });
  it("cloud: saved key, key for another address, or no key at all", () => {
    const cloud = { mode: "cloud" as const, apiBase: OLLAMA_CLOUD_BASE };
    expect(ollamaKeyPlaceholder({ ...cloud, editing: false, hasSavedKey: false })).toBe("Paste your Ollama API key");
    expect(ollamaKeyPlaceholder({ ...cloud, editing: true, hasSavedKey: true, savedApiBase: "https://www.ollama.com" })).toBe(
      "Saved — leave blank to keep it",
    );
    expect(ollamaKeyPlaceholder({ ...cloud, ...edit })).toBe("Enter the key again for this address");
    expect(ollamaKeyPlaceholder({ ...cloud, ...edit, hasSavedKey: false })).toBe("Paste your Ollama API key");
  });
});

describe("localProbeKey", () => {
  it("withholds a typed key while the endpoint is being edited", () => {
    expect(localProbeKey(" k ", false)).toBe("k");
    expect(localProbeKey("k", true)).toBe("");
    expect(localProbeKey("", false)).toBe("");
  });
});

describe("probeErrorMessage", () => {
  it("is a readable sentence, and nothing for an abort", () => {
    expect(probeErrorMessage(false)).toBe(OLLAMA_PROBE_FAILED_MESSAGE);
    expect(OLLAMA_PROBE_FAILED_MESSAGE).toBe("Couldn't check Ollama right now. Try again.");
    expect(probeErrorMessage(true)).toBeNull();
  });
});

describe("localProbeView", () => {
  const r = (reachable: boolean, models: OllamaModel[], message = "") => ({ reachable, version: "", models, message, detail: "" });
  it("tells a failed model list apart from an empty one", () => {
    expect(localProbeView(null, true)).toBe("looking");
    expect(localProbeView(r(false, []), true)).toBe("not-running");
    expect(localProbeView(r(false, [], "Ollama isn't running at gpu:1."), false)).toBe("unreachable");
    expect(localProbeView(r(true, [], "Ollama is running, but its model list could not be read."), true)).toBe("list-failed");
    expect(localProbeView(r(true, []), true)).toBe("no-models");
    expect(localProbeView(r(true, [m("qwen3:8b", true)]), false)).toBe("models");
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
      ["qwen3:4b-instruct", "2.5 GB", false],
      ["gpt-oss:20b", "14 GB", false],
    ]);
  });
  it("uses the mockup's notes", () => {
    expect(RECOMMENDED_OLLAMA_MODELS.map((r) => r.note)).toEqual([
      "Good balance of speed and accuracy",
      "Faster on laptops, less accurate",
      "Best answers, needs 16 GB+ memory",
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
    expect(ollamaProfileLabel("qwen3:4b-instruct", "local")).toBe("Qwen3 4B Instruct");
    expect(ollamaProfileLabel("qwen3:4b-instruct-2507-q4_K_M", "local")).toBe("Qwen3 4B Instruct 2507 q4_K_M");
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

describe("ollamaModelName", () => {
  it("strips the litellm prefix only", () => {
    expect(ollamaModelName("ollama_chat/qwen3:8b")).toBe("qwen3:8b");
    expect(ollamaModelName("ollama/llama3.1")).toBe("llama3.1");
    expect(ollamaModelName("ollama_chat/hf.co/bartowski/Qwen3-8B-GGUF:Q4_K_M")).toBe("hf.co/bartowski/Qwen3-8B-GGUF:Q4_K_M");
    expect(ollamaModelName("qwen3:8b")).toBe("qwen3:8b");
    expect(ollamaModelName("")).toBe("");
  });
});

describe("reconcileOllamaModel", () => {
  const models = [m("gemma3:4b", false), m("qwen3:8b", true), m("llama3.1:8b", true)];
  it("keeps a current model that is in the list", () => {
    expect(reconcileOllamaModel("ollama_chat/llama3.1:8b", undefined, models)).toBe("ollama_chat/llama3.1:8b");
    expect(reconcileOllamaModel("ollama/gemma3:4b", undefined, models)).toBe("ollama/gemma3:4b");
  });
  it("keeps the saved model even when it is missing, so opening an edit changes nothing", () => {
    expect(reconcileOllamaModel("ollama_chat/glm-5.2:cloud", "ollama_chat/glm-5.2:cloud", models)).toBe(
      "ollama_chat/glm-5.2:cloud",
    );
    expect(reconcileOllamaModel("ollama_chat/glm-5.2:cloud", "ollama_chat/glm-5.2:cloud", [])).toBe("ollama_chat/glm-5.2:cloud");
  });
  it("picks the default for an empty or unknown model", () => {
    expect(reconcileOllamaModel("", undefined, models)).toBe("ollama_chat/qwen3:8b");
    expect(reconcileOllamaModel("ollama_chat/gone:1b", "ollama_chat/other:2b", models)).toBe("ollama_chat/qwen3:8b");
  });
  it("clears the model when nothing can be picked", () => {
    expect(reconcileOllamaModel("ollama_chat/gone:1b", undefined, [])).toBe("");
    expect(reconcileOllamaModel("", undefined, [m("gemma3:4b", false)])).toBe("");
  });
});

describe("planOllamaSave", () => {
  const local = {
    mode: "local" as const,
    apiBase: "http://localhost:11434",
    apiKey: "",
    model: "ollama_chat/qwen3:8b",
    typedLabel: "",
  };
  const cloud = { ...local, mode: "cloud" as const, apiBase: "https://ollama.com", apiKey: "k", model: "ollama_chat/glm-5.2" };

  it("create: tests, labels from the model and mode, waits long enough for a local preload", () => {
    const plan = planOllamaSave(local, null);
    expect(plan).toMatchObject({ runTest: true, label: "Qwen3 8B", apiBase: "http://localhost:11434", model: "ollama_chat/qwen3:8b" });
    expect(plan.testTimeoutMs).toBe(OLLAMA_LOCAL_TEST_TIMEOUT_MS);
    expect(OLLAMA_LOCAL_TEST_TIMEOUT_MS).toBe(140000);
    const cloudPlan = planOllamaSave(cloud, null);
    expect(cloudPlan.label).toBe("Glm 5.2 (Cloud)");
    // The backend allows 45 s x 2 tries for Cloud; the default 30 s would give up first.
    expect(cloudPlan.testTimeoutMs).toBe(OLLAMA_CLOUD_TEST_TIMEOUT_MS);
    expect(OLLAMA_CLOUD_TEST_TIMEOUT_MS).toBe(100000);
  });

  it("create: saves the transport base, without a trailing /api", () => {
    expect(planOllamaSave({ ...local, apiBase: "http://localhost:11434/api/" }, null).apiBase).toBe("http://localhost:11434");
    expect(planOllamaSave({ ...local, apiBase: "gpu-box:11434/API" }, null).apiBase).toBe("http://gpu-box:11434");
  });

  it("create: keeps a typed label and fills an empty endpoint", () => {
    expect(planOllamaSave({ ...local, typedLabel: "  My Qwen ", apiBase: " " }, null)).toMatchObject({
      label: "My Qwen",
      apiBase: "http://localhost:11434",
    });
  });

  it("edit: skips the test when nothing connection-relevant changed", () => {
    const saved = { model: "ollama_chat/qwen3:8b", api_base: "http://127.0.0.1:11434" };
    expect(planOllamaSave({ ...local, typedLabel: "Renamed" }, saved)).toMatchObject({ runTest: false, label: "Renamed" });
    expect(planOllamaSave({ ...local, model: "ollama_chat/qwen3:4b" }, saved).runTest).toBe(true);
    expect(planOllamaSave({ ...local, apiKey: "secret" }, saved).runTest).toBe(true);
  });

  it("edit: a typed label is always saved verbatim, an empty one gives the live auto label", () => {
    const saved = { model: "ollama_chat/qwen3:8b", api_base: "http://localhost:11434" };
    expect(planOllamaSave({ ...local, model: "ollama_chat/qwen3:4b", typedLabel: "Qwen3 8B" }, saved).label).toBe("Qwen3 8B");
    expect(planOllamaSave({ ...local, model: "ollama_chat/qwen3:4b", typedLabel: "Work" }, saved).label).toBe("Work");
    expect(planOllamaSave({ ...local, model: "ollama_chat/qwen3:4b", typedLabel: "  " }, saved).label).toBe("Qwen3 4B");
    expect(planOllamaSave({ ...cloud, typedLabel: "" }, saved).label).toBe("Glm 5.2 (Cloud)");
  });

  it("edit: Cloud to local clears the saved key, otherwise only a typed key is sent", () => {
    const savedCloud = { model: "ollama_chat/glm-5.2", api_base: "https://ollama.com" };
    const savedLocal = { model: "ollama_chat/qwen3:8b", api_base: "http://localhost:11434" };
    expect(planOllamaSave(local, savedCloud).updateApiKey).toBe("");
    expect(planOllamaSave({ ...local, apiKey: "lan-key" }, savedCloud).updateApiKey).toBe("lan-key");
    expect(planOllamaSave(local, savedLocal).updateApiKey).toBeUndefined();
    expect(planOllamaSave({ ...cloud, apiKey: "" }, savedCloud).updateApiKey).toBeUndefined();
    expect(planOllamaSave({ ...cloud, apiKey: " new-key\n" }, savedCloud).updateApiKey).toBe("new-key");
  });

  it("edit: a Cloud profile saved with www keeps its key on a rename-only save", () => {
    const savedWww = { model: "ollama_chat/glm-5.2", api_base: "https://www.ollama.com" };
    expect(planOllamaSave({ ...cloud, apiKey: "", typedLabel: "Renamed" }, savedWww)).toMatchObject({
      runTest: false,
      updateApiKey: undefined,
    });
  });

  it("trims a pasted key for the create and the test", () => {
    expect(planOllamaSave({ ...cloud, apiKey: "  abc \n" }, null).apiKey).toBe("abc");
  });
});

describe("initialOllamaLabelInput", () => {
  it("empties a saved label that is just the automatic one, so the placeholder shows the live label", () => {
    expect(initialOllamaLabelInput("Qwen3 8B", "qwen3:8b", "local")).toBe("");
    expect(initialOllamaLabelInput("Glm 5.2 (Cloud)", "glm-5.2", "cloud")).toBe("");
  });
  it("keeps a customised label", () => {
    expect(initialOllamaLabelInput("Work Qwen", "qwen3:8b", "local")).toBe("Work Qwen");
    // The local auto label is a custom name for a Cloud profile, and the other way round.
    expect(initialOllamaLabelInput("Glm 5.2", "glm-5.2", "cloud")).toBe("Glm 5.2");
    expect(initialOllamaLabelInput("Qwen3 8B (Cloud)", "qwen3:8b", "local")).toBe("Qwen3 8B (Cloud)");
  });
});
