import { copyText } from "../../lib/copyText";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import {
  ArrowUpRight,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  Download,
  Info,
  Loader2,
  RefreshCw,
  TriangleAlert,
} from "lucide-react";
import { bff, type LlmConfigsResponse, type LlmProfile, type OllamaModelsResponse } from "../../api/bff";
import { cn } from "../../lib/cn";
import { useBackendComputer } from "../../state/accountContext";
import { formatConnectionError } from "./llmModelOptions";
import {
  DEFAULT_OLLAMA_BASE,
  OLLAMA_CLOUD_BASE,
  RECOMMENDED_OLLAMA_MODELS,
  baseForMode,
  connectBlockReason,
  firstToolModel,
  formatSize,
  isLatestProbe,
  localProbeKey,
  localProbeView,
  modeForBase,
  normalizeOllamaBase,
  ollamaKeyPlaceholder,
  ollamaModelName,
  ollamaProfileLabel,
  ollamaTransportBase,
  planOllamaSave,
  probeErrorMessage,
  reconcileOllamaModel,
  type OllamaMode,
  type OllamaModel,
} from "./ollama";

export type OllamaPanelValue = {
  mode: OllamaMode;
  apiBase: string;
  apiKey: string;
  /** ollama_chat/<name>, or "" while nothing is chosen. */
  model: string;
  /** The endpoint could not be probed, so the model name is typed by hand. */
  manualModel: boolean;
  /** Set when the chosen model cannot use tools; Connect stays disabled. */
  blockReason: string | null;
};

export function initialOllamaValue(profile: { model: string; api_base: string } | null): OllamaPanelValue {
  return {
    mode: profile ? modeForBase(profile.api_base) : "local",
    apiBase: profile?.api_base || DEFAULT_OLLAMA_BASE,
    apiKey: "",
    model: profile?.model ?? "",
    manualModel: false,
    blockReason: null,
  };
}

export type OllamaSaveOutcome =
  | { ok: true; response: LlmConfigsResponse; selectId: string; label: string }
  | { ok: false; error: string; timedOut: boolean };

/** Tests (unless nothing connection-relevant changed, or `skipTest`) and then creates or updates the profile. */
export async function saveOllamaProfile(args: {
  value: OllamaPanelValue;
  typedLabel: string;
  /** The editable profile being edited; null for a create. */
  profile: LlmProfile | null;
  skipTest?: boolean;
  /** Create it for everyone on a shared server. */
  shared?: boolean;
  /** Called with the model's label before a local draft test, which preloads the model. */
  onLoadingModel?: (label: string) => void;
}): Promise<OllamaSaveOutcome> {
  const { value, profile } = args;
  if (value.blockReason) return { ok: false, error: value.blockReason, timedOut: false };
  const plan = planOllamaSave({ ...value, typedLabel: args.typedLabel }, profile);
  if (!ollamaModelName(plan.model)) return { ok: false, error: "Choose a model first", timedOut: false };

  if (plan.runTest && !args.skipTest) {
    if (value.mode === "local") args.onLoadingModel?.(ollamaProfileLabel(ollamaModelName(plan.model), "local"));
    const test = await bff.testLlmDraft(
      {
        profile_id: profile?.id,
        provider: "ollama",
        model: plan.model,
        api_key: plan.apiKey || undefined,
        api_base: plan.apiBase,
        shared: args.shared,
      },
      { timeoutMs: plan.testTimeoutMs },
    );
    if (!test.ok) {
      return {
        ok: false,
        error: formatConnectionError("ollama", plan.model, test.message || "Connection failed", test.detail, plan.apiBase),
        timedOut: test.timed_out,
      };
    }
  }

  if (profile) {
    const response = await bff.updateLlmConfig(profile.id, {
      label: plan.label,
      model: plan.model,
      api_base: plan.apiBase,
      api_key: plan.updateApiKey,
    });
    return { ok: true, response, selectId: profile.id, label: plan.label };
  }
  const response = await bff.createLlmConfig({
    label: plan.label,
    provider: "ollama",
    model: plan.model,
    api_key: plan.apiKey,
    api_base: plan.apiBase,
    enabled: true,
    set_default: false,
    shared: args.shared,
  });
  const selectId =
    response.created_id ||
    (response.profiles.find((item) => item.model === plan.model && item.provider === "ollama")?.id ?? response.default_model_id);
  return { ok: true, response, selectId, label: plan.label };
}

type ProbeState = {
  /** mode|base the result belongs to; a re-check of the same target keeps showing the old result. */
  target: string;
  checking: boolean;
  result: OllamaModelsResponse | null;
};

const INPUT =
  "h-11 w-full rounded-xl border border-line bg-card px-3.5 text-[14px] text-ink outline-none transition focus:border-accent disabled:bg-surface disabled:text-muted";
const LABEL = "text-[12.5px] font-medium text-muted";
const PILL_PRIMARY =
  "inline-flex h-9 items-center gap-1.5 rounded-full bg-invert px-4 text-[13.5px] font-medium text-invert-ink transition hover:opacity-90 disabled:opacity-45";
const PILL_SECONDARY =
  "inline-flex h-9 items-center gap-1.5 rounded-full border border-line bg-card px-4 text-[13.5px] font-medium text-ink transition hover:bg-hover disabled:opacity-45";
const NO_TOOLS_TEXT =
  "AurigaSQL needs tools to look up your tables and run SQL, so this model can't answer data questions. Pick a model marked Tools, or download one.";
const CLOUD_NOTICE =
  "Models run on Ollama's servers. Your questions, table names and query results are sent to Ollama, and usage counts toward your Ollama plan.";

function modelLabel(name: string): string {
  return ollamaProfileLabel(name, "local");
}

function plural(count: number, word: string): string {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

function withBlockReason(next: OllamaPanelValue, models: OllamaModel[] | null): OllamaPanelValue {
  const listed = models?.find((model) => model.name === ollamaModelName(next.model));
  return { ...next, blockReason: next.manualModel ? null : connectBlockReason(listed) };
}

export function OllamaModelPanel(props: {
  value: OllamaPanelValue;
  onChange: (next: OllamaPanelValue) => void;
  profileId?: string;
  savedApiBase?: string;
  savedModel?: string;
  /** The edited profile has a saved key (api_key_masked is non-empty). */
  hasSavedKey?: boolean;
  disabled?: boolean;
}) {
  const computer = useBackendComputer();
  const { value, onChange, profileId, savedApiBase, savedModel, hasSavedKey, disabled } = props;
  const savedMode = savedApiBase !== undefined ? modeForBase(savedApiBase) : null;
  const savedCloudKey = Boolean(profileId) && savedMode === "cloud";

  const [probe, setProbe] = useState<ProbeState>({ target: "", checking: false, result: null });
  const [checkCount, setCheckCount] = useState(0);
  // Cloud probes run on key blur: the trimmed key last blurred, or null before any blur. Until then a
  // saved Cloud profile probes with its saved key ("").
  const [blurredKey, setBlurredKey] = useState<string | null>(null);
  const cloudProbeKey = blurredKey ?? (savedCloudKey ? "" : null);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [showDownloads, setShowDownloads] = useState(false);
  // True between an endpoint edit and the field's blur; see localProbeKey.
  const [endpointEditing, setEndpointEditing] = useState(false);
  const seqRef = useRef(0);
  const endpointRef = useRef<HTMLInputElement | null>(null);
  const ids = useId();

  // Probe results are applied to the value as it is when they arrive, not as it was when they started.
  const latest = useRef({ value, onChange, savedModel });
  latest.current = { value, onChange, savedModel };

  // localBase is for comparing addresses only; requests go to the address as typed (transportBase).
  const localBase = normalizeOllamaBase(value.apiBase);
  const transportBase = ollamaTransportBase(value.apiBase);
  // A typed key is not sent with the debounced probes of a half-typed endpoint: while the endpoint field is
  // being edited the probe goes out without it, and its blur re-runs the probe with the key. Simpler than
  // holding endpoint probes until blur, and the endpoint still probes as you type.
  const localKey = value.mode === "local" ? localProbeKey(value.apiKey, endpointEditing) : "";
  // JSON keeps "no probe yet" (null) apart from "probe with the saved key" ("").
  const target = value.mode === "cloud" ? `cloud|${JSON.stringify(cloudProbeKey)}` : `local|${transportBase}`;
  const result = probe.target === target ? probe.result : null;
  const checking = probe.checking;
  const models = result?.models ?? null;

  useEffect(() => {
    if (value.mode === "cloud" && cloudProbeKey === null) {
      setProbe({ target, checking: false, result: null });
      return;
    }
    const seq = ++seqRef.current;
    const controller = new AbortController();
    setProbe((current) => ({ target, checking: true, result: current.target === target ? current.result : null }));
    const payload =
      value.mode === "cloud"
        ? { api_base: OLLAMA_CLOUD_BASE, ...(cloudProbeKey ? { api_key: cloudProbeKey } : { profile_id: profileId }) }
        : { api_base: value.apiBase, api_key: localKey || undefined, profile_id: profileId };

    const apply = (response: OllamaModelsResponse) => {
      if (!isLatestProbe(seq, seqRef.current)) return;
      setProbe({ target, checking: false, result: response });
      const { value: current, onChange: emit, savedModel: saved } = latest.current;
      const manualModel =
        current.mode === "local" && !response.reachable && normalizeOllamaBase(current.apiBase) !== DEFAULT_OLLAMA_BASE;
      const model = manualModel ? current.model : reconcileOllamaModel(current.model, saved, response.models);
      const next = withBlockReason({ ...current, model, manualModel }, response.models);
      if (next.model !== current.model || next.manualModel !== current.manualModel || next.blockReason !== current.blockReason) {
        emit(next);
      }
    };

    // A short pause so typing an endpoint probes once, not per keystroke.
    const timer = window.setTimeout(() => {
      bff
        .ollamaModels(payload, controller.signal)
        .then(apply)
        .catch(() => {
          // The raw error (timeout, network) means nothing to the user; an abort is a superseded probe.
          const message = probeErrorMessage(controller.signal.aborted);
          if (message === null) return;
          apply({ reachable: false, version: "", models: [], message, detail: "" });
        });
    }, 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
    // `target` already covers mode, base and cloud key; profileId is fixed for the panel's life.
  }, [target, localKey, checkCount, profileId]);

  function change(next: Partial<OllamaPanelValue>, knownModels: OllamaModel[] | null = models) {
    onChange(withBlockReason({ ...value, ...next }, knownModels));
  }

  function chooseMode(mode: OllamaMode) {
    if (disabled || mode === value.mode) return;
    // The saved model only makes sense in the mode it was saved in.
    const model = savedModel && savedMode === mode ? savedModel : "";
    // Back to local restores the saved local endpoint, so a toggle round trip does not lose it.
    change({ mode, apiBase: baseForMode(mode, savedApiBase), apiKey: "", model, manualModel: false }, null);
    setBlurredKey(null);
    setEndpointEditing(false);
    setShowDownloads(false);
  }

  function selectModel(name: string) {
    change({ model: `ollama_chat/${name}` });
    setShowDownloads(false);
  }

  function checkAgain() {
    setCheckCount((count) => count + 1);
  }

  function useDifferentAddress() {
    setAdvancedOpen(true);
    window.requestAnimationFrame(() => endpointRef.current?.focus());
  }

  // Only an Ollama whose model list was read can say a model is missing.
  const listRead = result?.reachable === true && !(result.models.length === 0 && result.message);
  const savedNotListed =
    Boolean(value.model) && listRead && !result!.models.some((m) => m.name === ollamaModelName(value.model));
  const alternative = models ? firstToolModel(models) : undefined;

  const modeToggle = (
    <div
      role="radiogroup"
      aria-label="Where models run"
      className="grid grid-cols-2 gap-1 rounded-xl bg-hover p-1"
      onKeyDown={(event) => {
        if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) return;
        event.preventDefault();
        const next = value.mode === "local" ? "cloud" : "local";
        chooseMode(next);
        event.currentTarget.querySelector<HTMLButtonElement>(`[data-mode="${next}"]`)?.focus();
      }}
    >
      {(
        [
          ["local", `On ${computer}`],
          ["cloud", "Ollama Cloud"],
        ] as const
      ).map(([mode, label]) => {
        const checked = value.mode === mode;
        return (
          <button
            key={mode}
            type="button"
            role="radio"
            aria-checked={checked}
            data-mode={mode}
            tabIndex={checked ? 0 : -1}
            disabled={disabled}
            onClick={() => chooseMode(mode)}
            className={cn(
              "h-[34px] rounded-[9px] text-[13.5px] font-medium transition disabled:opacity-60",
              checked ? "bg-card text-ink shadow-[0_1px_3px_rgba(0,0,0,0.10)]" : "text-muted hover:text-ink",
            )}
          >
            {label}
          </button>
        );
      })}
    </div>
  );

  const refreshButton = (
    <button
      type="button"
      onClick={checkAgain}
      disabled={disabled || checking}
      title="Refresh model list"
      aria-label="Refresh model list"
      className="flex h-6 w-6 items-center justify-center rounded-full text-muted transition hover:bg-hover hover:text-ink disabled:opacity-60"
    >
      <RefreshCw className={cn("h-3.5 w-3.5", checking && "animate-spin")} />
    </button>
  );

  const runningLine = (text: string) => (
    <span className="flex items-center gap-[7px] text-[12.5px] text-muted">
      <span className="h-2 w-2 shrink-0 rounded-full bg-success" aria-hidden="true" />
      {text}
      {refreshButton}
    </span>
  );

  const modelSelect = (
    <ModelSelect
      models={models ?? []}
      selected={value.model}
      cloud={value.mode === "cloud"}
      notFound={value.mode === "local" && savedNotListed ? `Not found on ${computer}` : ""}
      placeholder={value.mode === "cloud" ? "Enter your API key to see models" : "No models yet"}
      disabled={disabled}
      onSelect={(name) => selectModel(name)}
      onDownload={value.mode === "local" ? () => setShowDownloads(true) : undefined}
    />
  );

  const blockedNotice = value.blockReason && (
    <div className="flex gap-3 rounded-[14px] border border-warn/30 bg-warn-soft px-4 py-3.5 text-warn">
      <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <div className="flex flex-col gap-2">
        <span className="text-[14px] font-semibold">{value.blockReason}</span>
        <span className="text-[13px] leading-5">{NO_TOOLS_TEXT}</span>
        <div className="mt-0.5 flex flex-wrap gap-2">
          {alternative && (
            <button
              type="button"
              disabled={disabled}
              onClick={() => selectModel(alternative.name)}
              className={cn(PILL_PRIMARY, "h-8 px-3.5 text-[13px]")}
            >
              Use {modelLabel(alternative.name)} instead
            </button>
          )}
          <button
            type="button"
            disabled={disabled}
            onClick={() => setShowDownloads(true)}
            className={cn(PILL_SECONDARY, "h-8 px-3.5 text-[13px]")}
          >
            Download a model
          </button>
        </div>
      </div>
    </div>
  );

  if (value.mode === "cloud") {
    const typedKey = value.apiKey.trim();
    const resultIsForKey = result !== null && cloudProbeKey === typedKey;
    const keyPlaceholder = ollamaKeyPlaceholder({
      mode: "cloud",
      editing: Boolean(profileId),
      hasSavedKey: Boolean(hasSavedKey),
      savedApiBase,
      apiBase: OLLAMA_CLOUD_BASE,
    });
    const keyLink = (
      <span className="text-[12px] text-muted">
        No key yet?{" "}
        <a href="https://ollama.com/settings/keys" target="_blank" rel="noreferrer" className="text-ink underline underline-offset-2 hover:text-muted">
          Create one in your Ollama account
        </a>
      </span>
    );
    return (
      <div className="-mt-1.5 flex flex-col gap-4">
        {/* Same wrapper as local mode, so switching modes keeps the radio (and its focus) mounted. */}
        <div className="flex flex-col gap-2">{modeToggle}</div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`${ids}-key`} className={LABEL}>
            API key
          </label>
          <input
            id={`${ids}-key`}
            type="password"
            autoComplete="off"
            value={value.apiKey}
            disabled={disabled}
            onChange={(event) => change({ apiKey: event.target.value })}
            onBlur={() => {
              // Probe once per key; re-blurring the same key does not call ollama.com again.
              if (typedKey !== cloudProbeKey) setBlurredKey(typedKey);
            }}
            className={INPUT}
            placeholder={keyPlaceholder}
          />
          {checking ? (
            <span className="inline-flex items-center gap-1.5 text-[12px] text-muted">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              Loading models…
            </span>
          ) : resultIsForKey && result.reachable ? (
            // ollama.com lists models for any key, so this must not claim the key works; Connect checks it.
            <span className="text-[12px] text-muted">
              {plural(result.models.length, "model")} available on Ollama Cloud. Your key is checked when you connect.
            </span>
          ) : resultIsForKey && result.message ? (
            <>
              <span className={cn("text-[12px]", typedKey || savedCloudKey ? "text-danger" : "text-muted")}>{result.message}</span>
              {keyLink}
            </>
          ) : (
            keyLink
          )}
        </div>
        <div className="flex flex-col gap-1.5">
          <span className={LABEL}>Model</span>
          {modelSelect}
        </div>
        {blockedNotice}
        <p className="flex gap-2 text-[12.5px] leading-5 text-muted">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {CLOUD_NOTICE}
        </p>
      </div>
    );
  }

  const isDefaultBase = localBase === DEFAULT_OLLAMA_BASE;
  const hasModels = (models?.length ?? 0) > 0;
  const view = localProbeView(result, isDefaultBase);
  let body: ReactNode;
  if (!result || view === "looking") {
    body = (
      <span className="inline-flex items-center gap-2 text-[12.5px] text-muted">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        Looking for Ollama…
      </span>
    );
  } else if (view === "not-running") {
    body = (
      <div className="flex flex-col gap-3.5 rounded-2xl border border-line bg-surface p-5">
        <div className="flex items-center gap-2.5">
          <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-danger" aria-hidden="true" />
          <span className="text-[15px] font-semibold text-ink">Ollama isn't running on {computer}</span>
        </div>
        <p className="text-[13.5px] leading-[21px] text-muted">
          AurigaSQL runs local models through Ollama. Install Ollama and open it, then check again. You don't need an API key.
        </p>
        <div className="flex flex-wrap items-center gap-2.5">
          <a href="https://ollama.com/download" target="_blank" rel="noreferrer" className={PILL_PRIMARY}>
            Get Ollama
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </a>
          <button type="button" onClick={checkAgain} disabled={disabled || checking} className={PILL_SECONDARY}>
            <RefreshCw className={cn("h-3.5 w-3.5", checking && "animate-spin")} aria-hidden="true" />
            Check again
          </button>
        </div>
        <p className="text-[12px] text-muted">
          Looked for Ollama at {localBase} ·{" "}
          <button type="button" onClick={useDifferentAddress} disabled={disabled} className="text-ink underline underline-offset-2 hover:text-muted">
            Use a different address
          </button>
        </p>
      </div>
    );
    if (value.model) {
      body = (
        <>
          {body}
          <div className="flex flex-col gap-1.5">
            <span className={LABEL}>Model</span>
            {modelSelect}
          </div>
        </>
      );
    }
  } else if (view === "unreachable") {
    body = (
      <>
        <div className="flex flex-col gap-3 rounded-2xl border border-line bg-surface p-4">
          <div className="flex items-start gap-2.5">
            <span className="mt-[5px] h-2.5 w-2.5 shrink-0 rounded-full bg-danger" aria-hidden="true" />
            <span className="text-[13.5px] leading-5 text-ink">{result.message || `Could not reach Ollama at ${transportBase}.`}</span>
          </div>
          <div>
            <button type="button" onClick={checkAgain} disabled={disabled || checking} className={PILL_SECONDARY}>
              <RefreshCw className={cn("h-3.5 w-3.5", checking && "animate-spin")} aria-hidden="true" />
              Check again
            </button>
          </div>
        </div>
        <label className="block space-y-1.5">
          <span className={LABEL}>Model name</span>
          <input
            value={ollamaModelName(value.model)}
            onChange={(event) => {
              const name = event.target.value.trim();
              change({ model: name ? `ollama_chat/${name}` : "", manualModel: true }, null);
            }}
            disabled={disabled}
            className={INPUT}
            placeholder="qwen3:8b"
          />
          <p className="text-[12px] text-faint">The model as named on that server. Connect checks that it answers.</p>
        </label>
      </>
    );
  } else if (view === "list-failed") {
    // Ollama answered but its model list could not be read: "Download a model" would be wrong advice.
    body = (
      <>
        <div className="flex flex-col gap-3 rounded-2xl border border-line bg-surface p-4">
          <span className="text-[13.5px] leading-5 text-ink">{result.message}</span>
          <div>
            <button type="button" onClick={checkAgain} disabled={disabled || checking} className={PILL_SECONDARY}>
              <RefreshCw className={cn("h-3.5 w-3.5", checking && "animate-spin")} aria-hidden="true" />
              Check again
            </button>
          </div>
        </div>
        {value.model ? (
          <div className="flex flex-col gap-1.5">
            <span className={LABEL}>Model</span>
            {modelSelect}
          </div>
        ) : null}
      </>
    );
  } else {
    body = (
      <>
        {hasModels || value.model ? (
          <div className="flex flex-col gap-1.5">
            <span className={LABEL}>Model</span>
            {modelSelect}
          </div>
        ) : null}
        {blockedNotice}
        {(!hasModels || showDownloads) && (
          <RecommendedModels
            heading={hasModels ? "Download another model in Terminal" : "Download a model in Terminal to get started"}
          />
        )}
      </>
    );
  }

  let statusLine: ReactNode = null;
  if (result?.reachable) {
    statusLine = runningLine(
      hasModels
        ? `Ollama is running · ${plural(models!.length, "model")} on ${computer}`
        : view === "list-failed"
          ? "Ollama is running"
          : `Ollama is running · no models on ${computer} yet`,
    );
  }

  return (
    <div className="-mt-1.5 flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        {modeToggle}
        {statusLine}
      </div>
      {body}
      <div className="flex flex-col gap-3">
        <button
          type="button"
          aria-expanded={advancedOpen}
          aria-controls={`${ids}-advanced`}
          onClick={() => setAdvancedOpen((open) => !open)}
          className="inline-flex items-center gap-1.5 self-start text-[12.5px] font-medium text-muted transition hover:text-ink"
        >
          <ChevronRight className={cn("h-3.5 w-3.5 transition-transform", advancedOpen && "rotate-90")} aria-hidden="true" />
          Advanced · {value.apiBase.trim() || DEFAULT_OLLAMA_BASE}
        </button>
        {advancedOpen && (
          <div id={`${ids}-advanced`} className="flex flex-col gap-4">
            <label className="block space-y-1.5">
              <span className={LABEL}>API endpoint</span>
              <input
                ref={endpointRef}
                value={value.apiBase}
                onChange={(event) => {
                  setEndpointEditing(true);
                  change({ apiBase: event.target.value }, null);
                }}
                onBlur={() => setEndpointEditing(false)}
                disabled={disabled}
                className={INPUT}
                placeholder={DEFAULT_OLLAMA_BASE}
              />
              <p className="text-[12px] text-faint">Change only if Ollama runs on another computer or port.</p>
            </label>
            <label className="block space-y-1.5">
              <span className={LABEL}>
                API key<span className="text-faint"> (optional)</span>
              </span>
              <input
                type="password"
                autoComplete="off"
                value={value.apiKey}
                onChange={(event) => change({ apiKey: event.target.value })}
                disabled={disabled}
                className={INPUT}
                placeholder={ollamaKeyPlaceholder({
                  mode: "local",
                  editing: Boolean(profileId),
                  hasSavedKey: Boolean(hasSavedKey),
                  savedApiBase,
                  apiBase: value.apiBase,
                })}
              />
            </label>
          </div>
        )}
      </div>
    </div>
  );
}

function ToolsBadge(props: { tools: boolean | null }) {
  if (props.tools === null) return null;
  return props.tools ? (
    <span className="shrink-0 rounded-full bg-success-soft px-2 py-0.5 text-[11px] font-medium text-success">Tools</span>
  ) : (
    <span className="shrink-0 rounded-full bg-warn-soft px-2 py-0.5 text-[11px] font-medium text-warn">No tools</span>
  );
}

function ModelSelect(props: {
  models: OllamaModel[];
  selected: string;
  cloud: boolean;
  notFound: string;
  placeholder: string;
  disabled?: boolean;
  onSelect: (name: string) => void;
  onDownload?: () => void;
}) {
  const computer = useBackendComputer();
  const { models, selected, onDownload } = props;
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const id = useId();
  const selectedName = ollamaModelName(selected);
  const listed = models.find((model) => model.name === selectedName);
  const count = models.length + (onDownload ? 1 : 0);
  const empty = !selected && models.length === 0;
  // With nothing listed there is nothing to pick; a saved model still shows as the current choice.
  const locked = props.disabled || models.length === 0;
  const optionId = (index: number) => `${id}-option-${index}`;

  useEffect(() => {
    if (!open) return;
    listRef.current?.focus();
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    window.addEventListener("pointerdown", onPointerDown);
    return () => window.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  useEffect(() => {
    if (open) document.getElementById(optionId(active))?.scrollIntoView({ block: "nearest" });
  }, [open, active]);

  function openList() {
    if (locked) return;
    setActive(Math.max(0, models.findIndex((model) => model.name === selectedName)));
    setOpen(true);
  }

  function close() {
    setOpen(false);
    buttonRef.current?.focus();
  }

  function choose(index: number) {
    if (index < models.length) props.onSelect(models[index].name);
    else onDownload?.();
    close();
  }

  function onListKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const moves: Record<string, (index: number) => number> = {
      ArrowDown: (index) => Math.min(count - 1, index + 1),
      ArrowUp: (index) => Math.max(0, index - 1),
      Home: () => 0,
      End: () => count - 1,
    };
    if (moves[event.key]) {
      event.preventDefault();
      setActive(moves[event.key]);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      choose(active);
    } else if (event.key === "Escape") {
      // Close only the list, not the Settings dialog around it.
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (event.key === "Tab") {
      setOpen(false);
    }
  }

  return (
    <div ref={rootRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? `${id}-list` : undefined}
        disabled={locked}
        onClick={() => (open ? setOpen(false) : openList())}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            openList();
          }
        }}
        className={cn(INPUT, "relative flex items-center gap-2.5 pr-10 text-left enabled:hover:bg-hover")}
      >
        {empty ? (
          <span className="flex-1 truncate text-muted">{props.placeholder}</span>
        ) : (
          <>
            <span className="min-w-0 flex-1 truncate" title={selectedName}>
              {modelLabel(selectedName)}
            </span>
            {props.notFound ? (
              <span className="shrink-0 text-[12px] text-faint">{props.notFound}</span>
            ) : (
              listed && (
                <>
                  <ToolsBadge tools={listed.tools} />
                  {!props.cloud && !listed.remote && formatSize(listed.size_bytes) && (
                    <span className="shrink-0 text-[12.5px] text-muted">{formatSize(listed.size_bytes)}</span>
                  )}
                </>
              )
            )}
          </>
        )}
        <ChevronDown className="pointer-events-none absolute right-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
      </button>
      {open && (
        <div className="mt-1.5 overflow-hidden rounded-2xl border border-line bg-card p-1.5 shadow-[0_8px_24px_rgba(24,32,28,0.10)]">
          <div
            ref={listRef}
            id={`${id}-list`}
            role="listbox"
            tabIndex={0}
            aria-label={props.cloud ? "Cloud models" : "Models"}
            aria-activedescendant={optionId(active)}
            onKeyDown={onListKeyDown}
            className="flex max-h-60 flex-col gap-0.5 overflow-y-auto outline-none"
          >
            {!props.cloud && (
              <span role="presentation" className="px-3 pb-1 pt-1.5 text-[11.5px] font-medium text-faint">
                On {computer}
              </span>
            )}
            {models.map((model, index) => {
              const isSelected = model.name === selectedName;
              // Cloud models (also :cloud ones pulled locally) run on Ollama's servers, so their size means nothing.
              const size = props.cloud || model.remote ? "" : formatSize(model.size_bytes);
              return (
                <div
                  key={model.name}
                  id={optionId(index)}
                  role="option"
                  aria-selected={isSelected}
                  title={model.name}
                  onMouseDown={(event) => event.preventDefault()}
                  onMouseEnter={() => setActive(index)}
                  onClick={() => choose(index)}
                  className={cn(
                    "flex cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-[14px] transition",
                    isSelected ? "bg-accent-soft text-accent" : index === active ? "bg-hover text-ink" : "text-ink",
                  )}
                >
                  <span className="min-w-0 flex-1 truncate">{modelLabel(model.name)}</span>
                  <ToolsBadge tools={model.tools} />
                  {size && <span className="shrink-0 text-[12.5px] text-muted">{size}</span>}
                  <Check className={cn("h-4 w-4 shrink-0", !isSelected && "invisible")} aria-hidden="true" />
                </div>
              );
            })}
            {onDownload && (
              <>
                <div role="presentation" className="mx-2 my-0.5 h-px bg-line/70" />
                <div
                  id={optionId(models.length)}
                  role="option"
                  aria-selected={false}
                  onMouseDown={(event) => event.preventDefault()}
                  onMouseEnter={() => setActive(models.length)}
                  onClick={() => choose(models.length)}
                  className={cn(
                    "flex cursor-pointer items-center gap-2.5 rounded-xl px-3 py-2 text-[14px] text-muted transition",
                    active === models.length && "bg-hover text-ink",
                  )}
                >
                  <Download className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span className="flex-1 truncate">Download another model…</span>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function RecommendedModels(props: { heading: string }) {
  const computer = useBackendComputer();
  const [copied, setCopied] = useState<string | null>(null);
  const timerRef = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timerRef.current), []);

  async function copy(name: string) {
    try {
      await copyText(`ollama pull ${name}`);
    } catch {
      return; // Clipboard blocked: the command stays on screen to copy by hand.
    }
    setCopied(name);
    window.clearTimeout(timerRef.current);
    timerRef.current = window.setTimeout(() => setCopied(null), 1500);
  }

  return (
    <div className="flex flex-col gap-2">
      <span className={LABEL}>{props.heading}</span>
      {RECOMMENDED_OLLAMA_MODELS.map((item) => (
        <div key={item.name} className="flex items-center gap-3 rounded-[14px] border border-line px-3.5 py-2.5">
          <div className="flex min-w-0 flex-1 flex-col gap-[3px]">
            <span className="flex items-center gap-2 text-[14px] font-medium text-ink">
              {item.label}
              {item.recommended && (
                <span className="rounded-full bg-hover px-2 py-0.5 text-[11px] font-medium text-ink">Recommended</span>
              )}
            </span>
            <span className="text-[12.5px] text-muted">
              {item.size} · {item.note}
            </span>
          </div>
          <span className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg bg-surface pl-2.5 pr-1 font-mono text-[12px] text-ink">
            ollama pull {item.name}
            <button
              type="button"
              onClick={() => void copy(item.name)}
              title="Copy command"
              aria-label="Copy command"
              className="flex h-6 min-w-6 items-center justify-center rounded-md px-1 text-muted transition hover:bg-hover hover:text-ink"
            >
              {copied === item.name ? (
                <span className="font-sans text-[11.5px] font-medium text-success">Copied</span>
              ) : (
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>
          </span>
        </div>
      ))}
      <p className="mt-0.5 text-[12px] leading-[18px] text-muted">
        When the download finishes, click refresh above. These models run on {computer} and can all run SQL.
      </p>
    </div>
  );
}
