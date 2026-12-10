import { describe, expect, it } from "vitest";
import type { LlmProfile } from "../../api/bff";
import {
  MODEL_OPTIONS,
  displayLabelForProfile,
  endpointAfterModelChange,
  formatConnectionError,
  profileListSubtitle,
} from "./llmModelOptions";

describe("xAI presets", () => {
  it("point at the versioned API path", () => {
    // https://api.x.ai has no /chat/completions; every request 404ed before the key was checked.
    expect(MODEL_OPTIONS.xai.length).toBeGreaterThan(0);
    for (const option of MODEL_OPTIONS.xai) expect(option.endpoint).toBe("https://api.x.ai/v1");
  });
});

describe("connection errors", () => {
  it("shows the backend's readable message for hosted providers", () => {
    const message = "OpenAI rejected the API key. Check that it is copied in full and still active.";
    expect(formatConnectionError("openai", "openai/gpt-5.4", message, "AuthenticationError: Incorrect API key provided")).toBe(message);
  });

  it("explains a stopped Ollama from the raw error", () => {
    const text = formatConnectionError(
      "ollama",
      "ollama_chat/qwen3:1.7b",
      "Could not reach http://127.0.0.1:11434. Check the endpoint URL and your network connection.",
      "litellm.APIConnectionError: OllamaException - [Errno 111] Connection refused",
    );
    expect(text).toContain("Ollama is not reachable");
  });

  it("explains an Ollama model that is not pulled yet from the raw error", () => {
    const text = formatConnectionError(
      "ollama",
      "ollama_chat/qwen3:1.7b",
      'Ollama could not find the model "qwen3:1.7b". It may be misspelled, retired, or not available to your account.',
      "litellm.APIConnectionError: OllamaException - model 'qwen3:1.7b' not found",
    );
    expect(text).toBe('Ollama is running, but qwen3:1.7b is not downloaded yet. Run "ollama pull qwen3:1.7b" in Terminal, then try again.');
  });

  it("shows Ollama Cloud's key rejection unchanged", () => {
    // The Cloud model probe lists models for any key; this draft-test message is where a bad key surfaces.
    const msg = "Ollama rejected the API key. Check that it is copied in full and still active.";
    expect(
      formatConnectionError("ollama", "ollama_chat/glm-5.2", msg, "litellm.AuthenticationError: unauthorized", "https://ollama.com"),
    ).toBe(msg);
  });

  it("Ollama hints only for the local default base", () => {
    const msg = "Could not reach the model.";
    expect(formatConnectionError("ollama", "ollama_chat/qwen3:8b", msg, "connection refused", "https://ollama.com")).toBe(msg);
    expect(formatConnectionError("ollama", "ollama_chat/qwen3:8b", msg, "connection refused", "http://192.168.1.5:11434")).toBe(msg);
    expect(formatConnectionError("ollama", "ollama_chat/qwen3:8b", msg, "connection refused", "http://127.0.0.1:11434/")).toContain("Start Ollama");
  });
});

describe("displayLabelForProfile", () => {
  const profile = (provider: string, model: string, label: string): LlmProfile => ({
    id: "p",
    label,
    provider,
    model,
    api_base: "",
    enabled: true,
    available: true,
    source: "user",
    read_only: false, shared: false,
    api_key_masked: "",
  });

  it("maps non-Ollama preset models to their preset label, as before", () => {
    expect(displayLabelForProfile(profile("openai", "openai/gpt-6.2-sol", "My label"))).toBe("GPT-6.2 Sol");
    expect(displayLabelForProfile(profile("gemini", "gemini/gemini-4-neon", "x"))).toBe("Gemini 4 Neon");
  });

  it("falls back to the raw model for a non-preset, non-Ollama model, as before", () => {
    expect(displayLabelForProfile(profile("other", "openai/my-model", "Mine"))).toBe("openai/my-model");
  });

  it("uses the saved label for Ollama profiles", () => {
    expect(displayLabelForProfile(profile("ollama", "ollama_chat/qwen3:8b", "Qwen3 8B (Cloud)"))).toBe("Qwen3 8B (Cloud)");
  });
});

describe("profileListSubtitle", () => {
  const base: LlmProfile = {
    id: "p",
    label: "x",
    provider: "ollama",
    model: "ollama_chat/qwen3:8b",
    api_base: "http://localhost:11434",
    enabled: true,
    available: true,
    source: "user",
    read_only: false, shared: false,
    api_key_masked: "",
  };
  it("shows the Ollama model name, and Ollama Cloud for a Cloud base", () => {
    expect(profileListSubtitle(base, "Ollama")).toBe("Ollama · qwen3:8b");
    expect(profileListSubtitle({ ...base, api_base: "http://gpu-box:11434" }, "Ollama")).toBe("Ollama · qwen3:8b");
    expect(profileListSubtitle({ ...base, model: "ollama_chat/glm-5.2", api_base: "https://www.ollama.com/" }, "Ollama")).toBe(
      "Ollama Cloud · glm-5.2",
    );
  });
  it("leaves other providers unchanged", () => {
    const openai = { ...base, provider: "openai", model: MODEL_OPTIONS.openai[0].value, api_base: "" };
    expect(profileListSubtitle(openai, "OpenAI")).toBe(`OpenAI · ${MODEL_OPTIONS.openai[0].label}`);
    const other = { ...base, provider: "other", model: "openai/custom-x", api_base: "https://ollama.com" };
    expect(profileListSubtitle(other, "Other")).toBe("Other · openai/custom-x");
  });
});

describe("endpointAfterModelChange", () => {
  const official = "https://api.moonshot.ai/v1";

  it("keeps an endpoint the user typed when they only switch models", () => {
    expect(endpointAfterModelChange("https://relay.example/v1", official, official)).toBe("https://relay.example/v1");
  });

  it("follows the preset when the field was empty or still on the previous preset", () => {
    expect(endpointAfterModelChange("", "", official)).toBe(official);
    expect(endpointAfterModelChange("https://old.example/v1", "https://old.example/v1", official)).toBe(official);
  });

  it("leaves the field alone when the next model has no preset endpoint", () => {
    expect(endpointAfterModelChange("https://relay.example/v1", official, "")).toBe("https://relay.example/v1");
  });
});
