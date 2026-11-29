// Model presets and connection-error wording for the LLM config form.
// Kept free of React and icon imports so it can be unit tested.

export const CUSTOM_MODEL_VALUE = "__custom_model__";
export const LOCAL_DEMO_MODEL = {
  label: "Local Model · Qwen3 1.7B",
  provider: "other" as const,
  model: "openai/Qwen3-1.7B-Q4_K_M",
  apiBase: "http://127.0.0.1:6021/v1",
  sizeLabel: "about 1.14 GB",
};

export type ProviderId = "openai" | "gemini" | "zai" | "anthropic" | "minimax" | "xai" | "kimi" | "ollama" | "other";

export type ModelOption = {
  value: string;
  label: string;
  endpoint: string;
  showEndpoint: boolean;
  displayName: string;
  custom?: boolean;
};

export const MODEL_OPTIONS: Record<ProviderId, ModelOption[]> = {
  openai: [
    {
      value: "openai/gpt-6.2-astra",
      label: "GPT-6.2 Astra",
      endpoint: "",
      showEndpoint: false,
      displayName: "GPT-6.2 Astra",
    },
    {
      value: "openai/gpt-6.2-sol",
      label: "GPT-6.2 Sol",
      endpoint: "",
      showEndpoint: false,
      displayName: "GPT-6.2 Sol",
    },
    {
      value: "openai/gpt-6.1-terra",
      label: "GPT-6.1 Terra",
      endpoint: "",
      showEndpoint: false,
      displayName: "GPT-6.1 Terra",
    },
    {
      value: "openai/gpt-6-luna",
      label: "GPT-6 Luna",
      endpoint: "",
      showEndpoint: false,
      displayName: "GPT-6 Luna",
    },
    {
      value: "openai/gpt-5.5",
      label: "GPT-5.5",
      endpoint: "",
      showEndpoint: false,
      displayName: "GPT-5.5",
    },
    {
      value: "openai/gpt-5.5-pro",
      label: "GPT-5.5 Pro",
      endpoint: "",
      showEndpoint: false,
      displayName: "GPT-5.5 Pro",
    },
    {
      value: "openai/gpt-5.4",
      label: "GPT-5.4",
      endpoint: "",
      showEndpoint: false,
      displayName: "GPT-5.4",
    },
    {
      value: "openai/gpt-5.4-pro",
      label: "GPT-5.4 Pro",
      endpoint: "",
      showEndpoint: false,
      displayName: "GPT-5.4 Pro",
    },
    {
      value: "openai/gpt-5.4-mini",
      label: "GPT-5.4 Mini",
      endpoint: "",
      showEndpoint: false,
      displayName: "GPT-5.4 Mini",
    },
    {
      value: CUSTOM_MODEL_VALUE,
      label: "Custom model",
      endpoint: "",
      showEndpoint: false,
      displayName: "Custom OpenAI",
      custom: true,
    },
  ],
  gemini: [
    {
      value: "gemini/gemini-4-carbon",
      label: "Gemini 4 Carbon",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 4 Carbon",
    },
    {
      value: "gemini/gemini-4-neon",
      label: "Gemini 4 Neon",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 4 Neon",
    },
    {
      value: "gemini/gemini-4-hydrogen",
      label: "Gemini 4 Hydrogen",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 4 Hydrogen",
    },
    {
      value: "gemini/gemini-4-argon",
      label: "Gemini 4 Argon",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 4 Argon",
    },
    {
      value: "gemini/gemini-3.8-flash",
      label: "Gemini 3.8 Flash",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 3.8 Flash",
    },
    {
      value: "gemini/gemini-3.6-flash",
      label: "Gemini 3.6 Flash",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 3.6 Flash",
    },
    {
      value: "gemini/gemini-3.5-flash-lite",
      label: "Gemini 3.5 Flash-Lite",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 3.5 Flash-Lite",
    },
    {
      value: "gemini/gemini-3.1-pro-preview",
      label: "Gemini 3.1 Pro",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 3.1 Pro",
    },
    {
      value: "gemini/gemini-3-flash-preview",
      label: "Gemini 3 Flash",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 3 Flash",
    },
    {
      value: "gemini/gemini-3.1-flash-lite",
      label: "Gemini 3.1 Flash-Lite",
      endpoint: "",
      showEndpoint: false,
      displayName: "Gemini 3.1 Flash-Lite",
    },
    {
      value: CUSTOM_MODEL_VALUE,
      label: "Custom model",
      endpoint: "",
      showEndpoint: false,
      displayName: "Custom Gemini",
      custom: true,
    },
  ],
  zai: [
    {
      value: "openai/glm-5.4",
      label: "GLM-5.4",
      endpoint: "https://api.z.ai/api/coding/paas/v4",
      showEndpoint: true,
      displayName: "GLM-5.4",
    },
    {
      value: "openai/glm-5.3",
      label: "GLM-5.3",
      endpoint: "https://api.z.ai/api/coding/paas/v4",
      showEndpoint: true,
      displayName: "GLM-5.3",
    },
    {
      value: "openai/glm-5.3-flash",
      label: "GLM-5.3 Flash",
      endpoint: "https://api.z.ai/api/coding/paas/v4",
      showEndpoint: true,
      displayName: "GLM-5.3 Flash",
    },
    {
      value: "openai/glm-5.2",
      label: "GLM-5.2",
      endpoint: "https://api.z.ai/api/coding/paas/v4",
      showEndpoint: true,
      displayName: "GLM-5.2",
    },
    {
      value: CUSTOM_MODEL_VALUE,
      label: "Custom model",
      endpoint: "https://api.z.ai/api/coding/paas/v4",
      showEndpoint: true,
      displayName: "Custom GLM",
      custom: true,
    },
  ],
  anthropic: [
    {
      value: "claude-fable-5-2",
      label: "Claude Fable 5.2",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Fable 5.2",
    },
    {
      value: "claude-opus-5-5",
      label: "Claude Opus 5.5",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Opus 5.5",
    },
    {
      value: "claude-sonnet-5-5",
      label: "Claude Sonnet 5.5",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Sonnet 5.5",
    },
    {
      value: "claude-haiku-5-5",
      label: "Claude Haiku 5.5",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Haiku 5.5",
    },
    {
      value: "claude-fable-5-1",
      label: "Claude Fable 5.1",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Fable 5.1",
    },
    {
      value: "claude-opus-5",
      label: "Claude Opus 5",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Opus 5",
    },
    {
      value: "claude-fable-5",
      label: "Claude Fable 5",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Fable 5",
    },
    {
      value: "claude-opus-4-8",
      label: "Claude Opus 4.8",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Opus 4.8",
    },
    {
      value: "claude-sonnet-5",
      label: "Claude Sonnet 5",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Sonnet 5",
    },
    {
      value: "claude-haiku-4-5",
      label: "Claude Haiku 4.5",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Haiku 4.5",
    },
    {
      value: "claude-opus-4-7",
      label: "Claude Opus 4.7",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Opus 4.7",
    },
    {
      value: "claude-opus-4-6",
      label: "Claude Opus 4.6",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Opus 4.6",
    },
    {
      value: "claude-sonnet-4-6",
      label: "Claude Sonnet 4.6",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Sonnet 4.6",
    },
    {
      value: "claude-opus-4-5",
      label: "Claude Opus 4.5",
      endpoint: "",
      showEndpoint: false,
      displayName: "Claude Opus 4.5",
    },
    {
      value: CUSTOM_MODEL_VALUE,
      label: "Custom model",
      endpoint: "",
      showEndpoint: false,
      displayName: "Custom Claude",
      custom: true,
    },
  ],
  minimax: [
    {
      value: "minimax/MiniMax-M3.1-Flash",
      label: "MiniMax M3.1 Flash",
      endpoint: "https://api.minimax.io/v1",
      showEndpoint: false,
      displayName: "MiniMax M3.1 Flash",
    },
    {
      value: "minimax/MiniMax-M3",
      label: "MiniMax M3",
      endpoint: "https://api.minimax.io/v1",
      showEndpoint: false,
      displayName: "MiniMax M3",
    },
    {
      value: CUSTOM_MODEL_VALUE,
      label: "Custom model",
      endpoint: "https://api.minimax.io/v1",
      showEndpoint: false,
      displayName: "Custom MiniMax",
      custom: true,
    },
  ],
  xai: [
    {
      value: "xai/grok-4.7",
      label: "Grok 4.7",
      endpoint: "https://api.x.ai/v1",
      showEndpoint: false,
      displayName: "Grok 4.7",
    },
    {
      value: "xai/grok-4.6",
      label: "Grok 4.6",
      endpoint: "https://api.x.ai/v1",
      showEndpoint: false,
      displayName: "Grok 4.6",
    },
    {
      value: "xai/grok-4.5",
      label: "Grok 4.5",
      endpoint: "https://api.x.ai/v1",
      showEndpoint: false,
      displayName: "Grok 4.5",
    },
    {
      value: "xai/grok-4.3",
      label: "Grok 4.3",
      endpoint: "https://api.x.ai/v1",
      showEndpoint: false,
      displayName: "Grok 4.3",
    },
    {
      value: "xai/grok-4.20-0309-reasoning",
      label: "Grok 4.20 Reasoning",
      endpoint: "https://api.x.ai/v1",
      showEndpoint: false,
      displayName: "Grok 4.20 Reasoning",
    },
    {
      value: "xai/grok-4.20-0309-non-reasoning",
      label: "Grok 4.20 Non-Reasoning",
      endpoint: "https://api.x.ai/v1",
      showEndpoint: false,
      displayName: "Grok 4.20 Non-Reasoning",
    },
    {
      value: CUSTOM_MODEL_VALUE,
      label: "Custom model",
      endpoint: "https://api.x.ai/v1",
      showEndpoint: false,
      displayName: "Custom Grok",
      custom: true,
    },
  ],
  kimi: [
    {
      value: "openai/kimi-k3.1-pro",
      label: "Kimi K3.1 Pro",
      endpoint: "https://api.moonshot.ai/v1",
      showEndpoint: false,
      displayName: "Kimi K3.1 Pro",
    },
    {
      value: "openai/kimi-k3.1-pro-highspeed",
      label: "Kimi K3.1 Pro Highspeed",
      endpoint: "https://api.moonshot.ai/v1",
      showEndpoint: false,
      displayName: "Kimi K3.1 Pro Highspeed",
    },
    {
      value: "openai/kimi-k3",
      label: "Kimi K3",
      endpoint: "https://api.moonshot.ai/v1",
      showEndpoint: false,
      displayName: "Kimi K3",
    },
    {
      value: CUSTOM_MODEL_VALUE,
      label: "Custom model",
      endpoint: "https://api.moonshot.ai/v1",
      showEndpoint: false,
      displayName: "Custom Kimi",
      custom: true,
    },
  ],
  ollama: [
    {
      value: "ollama_chat/qwen3:1.7b",
      label: "Local Model · Qwen3 1.7B",
      endpoint: "http://127.0.0.1:11434",
      showEndpoint: true,
      displayName: "Local Model · Qwen3 1.7B",
    },
    {
      value: "ollama_chat/codellama:latest",
      label: "Code Llama",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Code Llama",
    },
    {
      value: "ollama_chat/deepseek-r1:latest",
      label: "DeepSeek R1",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "DeepSeek R1",
    },
    {
      value: "ollama_chat/gemma3:latest",
      label: "Gemma 3",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Gemma 3",
    },
    {
      value: "ollama_chat/glm-5.2:cloud",
      label: "GLM-5.2 Cloud",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "GLM-5.2 Cloud",
    },
    {
      value: "ollama_chat/gpt-oss:20b",
      label: "GPT-OSS 20B",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "GPT-OSS 20B",
    },
    {
      value: "ollama_chat/llama3.1:latest",
      label: "Llama 3.1",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Llama 3.1",
    },
    {
      value: "ollama_chat/llama3.2:latest",
      label: "Llama 3.2",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Llama 3.2",
    },
    {
      value: "ollama_chat/mistral:latest",
      label: "Mistral",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Mistral",
    },
    {
      value: "ollama_chat/phi4:latest",
      label: "Phi-4",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Phi-4",
    },
    {
      value: "ollama_chat/qwen2.5-coder:latest",
      label: "Qwen2.5 Coder",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Qwen2.5 Coder",
    },
    {
      value: "ollama_chat/qwen3:latest",
      label: "Qwen3",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Qwen3",
    },
    {
      value: "ollama_chat/qwen3-coder:latest",
      label: "Qwen3 Coder",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Qwen3 Coder",
    },
    {
      value: CUSTOM_MODEL_VALUE,
      label: "Custom model",
      endpoint: "http://localhost:11434",
      showEndpoint: true,
      displayName: "Custom Ollama",
      custom: true,
    },
  ],
  other: [
    {
      value: LOCAL_DEMO_MODEL.model,
      label: LOCAL_DEMO_MODEL.label,
      endpoint: LOCAL_DEMO_MODEL.apiBase,
      showEndpoint: true,
      displayName: LOCAL_DEMO_MODEL.label,
    },
    {
      value: CUSTOM_MODEL_VALUE,
      label: "Custom model",
      endpoint: "",
      showEndpoint: true,
      displayName: "OpenAI-compatible API",
      custom: true,
    },
  ],
};

/**
 * `message` is the backend's readable sentence; `detail` is the raw provider error, used
 * only to recognise local setups (demo model, Ollama) that need specific instructions.
 */
export function formatConnectionError(provider: ProviderId, model: string, message: string, detail = ""): string {
  if (model === LOCAL_DEMO_MODEL.model) {
    return `Local demo model is not ready yet. Use Demo to download ${LOCAL_DEMO_MODEL.label} and start the bundled llama-server.`;
  }
  if (provider !== "ollama") return message;
  const lower = `${detail} ${message}`.toLowerCase();
  const modelName = model.replace(/^ollama_chat\//, "");
  if (lower.includes("model") && lower.includes("not found")) {
    return `Ollama is running, but ${modelName} is not downloaded yet. Run "ollama pull ${modelName}" in Terminal, then try again.`;
  }
  if (
    lower.includes("connection refused") ||
    lower.includes("failed to connect") ||
    lower.includes("connection error") ||
    lower.includes("could not connect")
  ) {
    return `Ollama is not reachable at http://127.0.0.1:11434. Start Ollama, run "ollama pull ${modelName}", then try again.`;
  }
  return message;
}
