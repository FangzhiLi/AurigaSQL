#!/usr/bin/env python3
"""Validate every preset model in Settings -> LLM Config against real provider APIs.

Two layers per model:

  ping   POST {backend}/llm/configs/test, the exact endpoint the Settings "Test"
         button calls (plain text, temperature=0, max_tokens=16). Proves the key,
         endpoint and model string are accepted.
  agent  litellm.completion with the parameters the agent runtime uses
         (backend/runtime/runtime.py RegistryLiteLLMConnector): tools, temperature=0,
         max_tokens=64000, num_retries=0. Proves the model works in a real chat.
         A model can pass ping and still fail here (output-token limit, no tool support).
  utility  (opt-in: --layers utility) the small side calls in backend/api/handlers.py, each with
         its real prompt shape, temperature and max_tokens (kept in sync with handlers.py):
         data-source routing (1024 tokens), result analysis (2048), branch answer (900), title
         (512) and chart spec (1024). Thinking models can spend a small budget on reasoning and
         return no text (EMPTY) or get cut off (TRUNC).

The model list is parsed from MODEL_OPTIONS in
frontend/src/components/settings/llmModelOptions.ts, so it tracks the UI.

API keys come from environment variables only and are never printed:

  openai     OPENAI_API_KEY
  anthropic  ANTHROPIC_API_KEY
  gemini     GEMINI_API_KEY (or GOOGLE_API_KEY)
  zai        ZAI_API_KEY
  minimax    MINIMAX_API_KEY
  xai        XAI_API_KEY
  kimi       MOONSHOT_API_KEY (or KIMI_API_KEY)
  ollama     no key; skipped when the Ollama server is unreachable
  other      OPENAI_COMPATIBLE_API_KEY, optional (OpenAI-compatible API: a relay, or the
             bundled local demo model); skipped when the endpoint is not reachable

Models outside the presets (e.g. what a relay serves) go in with --extra-model, the way a
user types a custom Model ID:

  OPENAI_COMPATIBLE_API_KEY=... backend/.venv-runtime/bin/python tools/validate_llm_models.py \
    --provider other --model gpt- --api-base other=http://127.0.0.1:8317/v1 \
    --extra-model other=openai/gpt-6-sol --extra-model other=openai/gpt-5.6-terra

A provider without a key is reported as SKIP. Run it with the backend's venv so the
litellm version matches the server:

  backend/.venv-runtime/bin/python tools/validate_llm_models.py --list
  set -a; . ~/.config/aurigasql/llm-test-keys.env; set +a
  backend/.venv-runtime/bin/python tools/validate_llm_models.py --provider openai,anthropic
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parent.parent

# Use the backend's own per-call LiteLLM options (drop_params, reasoning_effort for side calls)
# so the direct layers test what the app sends. Checkouts without the helper send none.
sys.path.insert(0, str(REPO_ROOT / "backend"))
try:
    from shared.llm_compat import llm_call_kwargs as _backend_call_kwargs
except Exception:
    _backend_call_kwargs = None


def _call_options(model: str, side_call: bool, force_drop: bool) -> dict:
    options = dict(_backend_call_kwargs(model, side_call=side_call)) if _backend_call_kwargs else {}
    if force_drop:
        options["drop_params"] = True
    return options


MODAL_TSX = REPO_ROOT / "frontend/src/components/settings/llmModelOptions.ts"

KEY_ENV: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "zai": ("ZAI_API_KEY",),
    "minimax": ("MINIMAX_API_KEY",),
    "xai": ("XAI_API_KEY",),
    "kimi": ("MOONSHOT_API_KEY", "KIMI_API_KEY"),
    # Optional: an OpenAI-compatible relay usually needs a key; a local server does not.
    "other": ("OPENAI_COMPATIBLE_API_KEY",),
}
KEYLESS_PROVIDERS = {"ollama", "other"}

# Mirrors RegistryLiteLLMConnector.complete in backend/runtime/runtime.py.
RUNTIME_MAX_TOKENS = 64000
AGENT_TOOL = {
    "type": "function",
    "function": {
        "name": "execute_sql",
        "description": "Run a read-only SQL query against the connected database and return the rows.",
        "parameters": {
            "type": "object",
            "properties": {"sql": {"type": "string", "description": "The SQL query to run."}},
            "required": ["sql"],
        },
    },
}
AGENT_MESSAGES = [
    {"role": "system", "content": "You are a database agent. Use the execute_sql tool to answer questions."},
    {"role": "user", "content": "How many rows are in the table `orders`? Call the tool; do not answer from memory."},
]

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"

# Side calls made through handlers._call_llm_for_selected_model: (name, temperature, max_tokens,
# system prompt, user message). Prompts follow handlers.py closely so token use is realistic.
_SOURCES = (
    "- id=demo_bird_california_schools | name=California Schools | engine=sqlite | "
    "description=Schools, enrollment, SAT scores and free-meal eligibility in California\n"
    "- id=demo_bird_debit_card | name=Debit Card Specializing | engine=sqlite | "
    "description=Customers, gas stations, transactions and yearly consumption"
)
_QUESTION = "Which county has the most schools with an average SAT math score above 600?"
_SQL = "SELECT County, COUNT(*) AS n FROM schools JOIN satscores ON CDSCode = cds WHERE AvgScrMath > 600 GROUP BY County ORDER BY n DESC LIMIT 3;"
_RESULT = "County | n\nLos Angeles | 54\nSanta Clara | 41\nOrange | 33"
UTILITY_CALLS = [
    ("resolve", 0.0, 1024,
     "You route a user's database question to exactly one connected data source. Use the source name, "
     "database name, engine, and description. Return only compact JSON with keys source_id and reason. "
     "The source_id must exactly match one of the provided ids. Do not return markdown, commentary, or any "
     "text outside the JSON object.",
     f"Connected data sources:\n{_SOURCES}\n\nUser question:\n{_QUESTION}"),
    ("analyze", 0.2, 2048,
     "You are a data analyst. Given the user's question, the SQL and result, write a concise plain-language "
     "analysis. Directly answer the question and call out key numbers.",
     f"User question:\n{_QUESTION}\n\nSQL that produced the result:\n{_SQL}\n\nQuery result:\n{_RESULT}"),
    ("branch", 0.2, 900,
     "You answer a local follow-up from a canvas card. Answer only the user's new question using the provided "
     "parent-thread context. Do not plan or call tools, do not invent database results, and do not continue the "
     "full agent workflow. If the answer requires fresh SQL execution or unavailable data, say that briefly and "
     "explain what can be concluded from the context.",
     f'Parent-thread context:\n"""\nQ: {_QUESTION}\nSQL: {_SQL}\nResult:\n{_RESULT}\n"""\n\n'
     'User\'s local branch question:\n"""\nHow much more is Los Angeles than Orange, in percent?\n"""\n\n'
     "Respond with the direct answer only."),
    ("title", 0.0, 512,
     "You write very short titles that summarize a database question in 3 to 6 words. Reply with the title "
     "only, no quotes, no punctuation, Title Case.",
     _QUESTION),
    ("chart", 0.1, 1024,
     "Choose a chart specification for a SQL result table. Return JSON only with this schema: "
     '{"chart_type":"bar|line|scatter|histogram","title":"short title","x":"column","y":"column"}.',
     f"User question:\n{_QUESTION}\n\nQuery result table text:\n{_RESULT}\n\nRequested visualization:\nbar chart"),
]


@dataclass
class Preset:
    provider: str
    model: str
    endpoint: str
    label: str


@dataclass
class Result:
    provider: str
    model: str
    label: str
    ping: str = SKIP
    ping_detail: str = ""
    agent: str = SKIP
    agent_detail: str = ""
    utility: dict = field(default_factory=dict)
    seconds: float = 0.0
    secrets: list[str] = field(default_factory=list, repr=False)


# ---------------------------------------------------------------- preset parsing

def _const_object(src: str, name: str) -> dict[str, str]:
    match = re.search(rf"const {name} = \{{(.*?)\n\}};?", src, re.S)
    if not match:
        return {}
    return dict(re.findall(r'^\s*(\w+):\s*"([^"]*)"', match.group(1), re.M))


def parse_presets(path: Path = MODAL_TSX) -> list[Preset]:
    src = path.read_text(encoding="utf-8")
    block = re.search(r"const MODEL_OPTIONS[^=]*=\s*\{(.*?)\n\};", src, re.S)
    if not block:
        raise SystemExit(f"MODEL_OPTIONS not found in {path}; the parser needs updating")
    consts = {"LOCAL_DEMO_MODEL": _const_object(src, "LOCAL_DEMO_MODEL")}

    def resolve(expr: str) -> Optional[str]:
        expr = expr.strip().rstrip(",")
        if expr.startswith('"') and expr.endswith('"'):
            return expr[1:-1]
        ref = re.fullmatch(r"(\w+)\.(\w+)", expr)
        if ref and ref.group(1) in consts:
            return consts[ref.group(1)].get(ref.group(2))
        return None  # CUSTOM_MODEL_VALUE or anything unknown

    presets: list[Preset] = []
    for prov in re.finditer(r"^  (\w+): \[(.*?)^  \],", block.group(1), re.S | re.M):
        provider = prov.group(1)
        for obj in re.finditer(r"\{(.*?)\}", prov.group(2), re.S):
            fields = dict(re.findall(r"^\s*(\w+):\s*(.+?),?\s*$", obj.group(1), re.M))
            if fields.get("custom") == "true":
                continue
            model = resolve(fields.get("value", ""))
            if not model:
                continue
            presets.append(
                Preset(
                    provider=provider,
                    model=model,
                    endpoint=resolve(fields.get("endpoint", '""')) or "",
                    label=resolve(fields.get("label", '""')) or model,
                )
            )
    if not presets:
        raise SystemExit(f"No presets parsed from {path}; the parser needs updating")
    return presets


# ---------------------------------------------------------------- helpers

def api_key_for(provider: str) -> str:
    for name in KEY_ENV.get(provider, ()):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def redact(text: str, secrets: list[str], limit: int = 300) -> str:
    text = " ".join(str(text).split())
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def reachable(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True  # it answered; 401 from a relay without auth still means "up"
    except Exception:
        return False


def ollama_models(base: str) -> Optional[set[str]]:
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/api/tags", timeout=2.0) as resp:
            data = json.load(resp)
    except Exception:
        return None
    return {m.get("name", "") for m in data.get("models", [])}


# ---------------------------------------------------------------- the two layers

def run_ping(backend: str, provider: str, model: str, api_key: str, api_base: str, secrets: list[str]) -> tuple[str, str]:
    # Same body the modal sends: api_base is omitted when the form field is empty.
    body: dict[str, str] = {"provider": provider, "model": model}
    if api_key:
        body["api_key"] = api_key
    if api_base:
        body["api_base"] = api_base
    req = urllib.request.Request(
        backend.rstrip("/") + "/llm/configs/test",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")
        return FAIL, redact(f"HTTP {exc.code}: {detail}", secrets)
    except Exception as exc:
        return FAIL, redact(f"backend unreachable: {exc}", secrets)
    message = redact(data.get("message", ""), secrets)
    if not data.get("ok"):
        return FAIL, message
    if message == "Connection succeeded":
        # The handler's fallback text when the reply content is empty: usually a
        # reasoning model spending its 16 tokens on thinking.
        return WARN, "ok but empty reply (Test button would show success)"
    return PASS, message


def _credentials(provider: str, model: str, api_key: str, api_base: str) -> dict:
    # Mirrors shared.model_registry.resolve_credentials.
    out: dict = {}
    if api_base:
        out["api_base"] = api_base
    if api_key:
        out["api_key"] = api_key
    elif provider == "other" and api_base and model.startswith("openai/"):
        out["api_key"] = "not-needed"
    return out


def run_utility(provider: str, model: str, api_key: str, api_base: str, drop_params: bool, secrets: list[str]) -> dict:
    """One call per side feature. Mirrors handlers._call_llm_for_selected_model except
    num_retries (5 there, 0 here, to spare shared quotas) and the timeout."""
    import litellm

    litellm.suppress_debug_info = True
    out: dict = {}
    for name, temperature, max_tokens, system, user in UTILITY_CALLS:
        kwargs: dict = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "num_retries": 0,
            "timeout": 120,
            **_credentials(provider, model, api_key, api_base),
            **_call_options(model, side_call=True, force_drop=drop_params),
        }
        try:
            resp = litellm.completion(**kwargs)
        except Exception as exc:
            out[name] = {"status": "ERROR", "detail": redact(f"{type(exc).__name__}: {exc}", secrets, 160)}
            continue
        choice = resp.choices[0]
        usage = resp.usage
        details = getattr(usage, "completion_tokens_details", None) if usage else None
        content = choice.message.content
        info = {
            "finish_reason": choice.finish_reason,
            "completion_tokens": getattr(usage, "completion_tokens", None) if usage else None,
            "reasoning_tokens": getattr(details, "reasoning_tokens", None),
            "content_is_none": content is None,
        }
        text = (content or "").strip()
        if not text:
            # handlers._call_llm_for_selected_model calls content.strip(): None crashes there.
            status = "EMPTY"
        elif choice.finish_reason == "length":
            status = "TRUNC"
        else:
            status = "OK"
            if name in ("resolve", "chart"):
                try:
                    json.loads(text.strip("`").removeprefix("json").strip())
                except ValueError:
                    status = "BADJSON"
        out[name] = {"status": status, "detail": redact(text, secrets, 120), **info}
    return out


def run_agent(provider: str, model: str, api_key: str, api_base: str, max_tokens: int, secrets: list[str], drop_params: bool = False) -> tuple[str, str]:
    import litellm

    litellm.suppress_debug_info = True
    kwargs: dict = {
        "model": model,
        "messages": AGENT_MESSAGES,
        "tools": [AGENT_TOOL],
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "num_retries": 0,
        "timeout": 180,
        **_credentials(provider, model, api_key, api_base),
        **_call_options(model, side_call=False, force_drop=drop_params),
    }
    try:
        resp = litellm.completion(**kwargs)
    except Exception as exc:
        return FAIL, redact(f"{type(exc).__name__}: {exc}", secrets)
    choice = resp.choices[0]
    tool_calls = getattr(choice.message, "tool_calls", None) or []
    if tool_calls:
        call = tool_calls[0].function
        return PASS, redact(f"tool_call {call.name}({call.arguments})", secrets, 160)
    text = (choice.message.content or "").strip()
    return WARN, redact(f"no tool call (finish_reason={choice.finish_reason}): {text or '<empty>'}", secrets, 200)


def validate(preset: Preset, args: argparse.Namespace, ollama_cache: dict) -> Result:
    result = Result(provider=preset.provider, model=preset.model, label=preset.label)
    api_base = args.api_base.get(preset.provider, preset.endpoint)
    api_key = api_key_for(preset.provider)
    result.secrets = [api_key] if api_key else []

    if preset.provider in KEYLESS_PROVIDERS:
        if preset.provider == "ollama":
            if api_base not in ollama_cache:
                ollama_cache[api_base] = ollama_models(api_base)
            pulled = ollama_cache[api_base]
            if pulled is None:
                result.ping_detail = f"Ollama not reachable at {api_base}"
                return result
            name = preset.model.split("/", 1)[1]
            if name not in pulled:
                result.ping_detail = f"not pulled (ollama pull {name})"
                return result
        elif not reachable(api_base.rstrip("/") + "/models"):
            result.ping_detail = f"local model server not running at {api_base}"
            return result
    elif not api_key:
        result.ping_detail = f"no key ({' / '.join(KEY_ENV[preset.provider])})"
        return result

    started = time.monotonic()
    if "ping" in args.layers:
        result.ping, result.ping_detail = run_ping(args.backend, preset.provider, preset.model, api_key, api_base, result.secrets)
    if "agent" in args.layers:
        result.agent, result.agent_detail = run_agent(preset.provider, preset.model, api_key, api_base, args.max_tokens, result.secrets, args.drop_params)
    if "utility" in args.layers:
        result.utility = run_utility(preset.provider, preset.model, api_key, api_base, args.drop_params, result.secrets)
    result.seconds = round(time.monotonic() - started, 1)
    return result


# ---------------------------------------------------------------- CLI

def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend", default=os.environ.get("AURIGASQL_BACKEND", "http://127.0.0.1:6003"))
    parser.add_argument("--provider", help="comma-separated providers to test (default: all)")
    parser.add_argument("--model", help="only models whose id contains this substring")
    parser.add_argument("--layers", default="ping,agent", help="comma list of ping, agent, utility (default ping,agent)")
    parser.add_argument("--drop-params", action="store_true",
                        help="force drop_params=True on the direct layers (preview on code without llm_compat)")
    parser.add_argument("--max-tokens", type=int, default=RUNTIME_MAX_TOKENS, help="agent layer max_tokens (runtime default 64000)")
    parser.add_argument("--api-base", action="append", default=[], metavar="PROVIDER=URL", help="override a provider's preset endpoint")
    parser.add_argument("--extra-model", action="append", default=[], metavar="PROVIDER=MODEL",
                        help="also test a model id that is not a preset (a custom Model ID)")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--json", type=Path, help="also write the full report to this file")
    parser.add_argument("--list", action="store_true", help="print the parsed presets and key status, call nothing")
    args = parser.parse_args(argv)
    args.layers = {layer.strip() for layer in args.layers.split(",") if layer.strip()}
    if not args.layers or not args.layers <= {"ping", "agent", "utility"}:
        parser.error("--layers accepts ping, agent, utility")
    overrides = {}
    for item in args.api_base:
        provider, sep, url = item.partition("=")
        if not sep:
            parser.error(f"--api-base expects PROVIDER=URL, got {item!r}")
        overrides[provider.strip()] = url.strip()
    args.api_base = overrides
    extras = []
    for item in args.extra_model:
        provider, sep, model = item.partition("=")
        if not sep:
            parser.error(f"--extra-model expects PROVIDER=MODEL, got {item!r}")
        extras.append(Preset(provider=provider.strip(), model=model.strip(), endpoint="", label=model.strip()))
    args.extra_model = extras
    return args


def select(presets: list[Preset], args: argparse.Namespace) -> list[Preset]:
    if args.provider:
        wanted = {p.strip() for p in args.provider.split(",")}
        unknown = wanted - {p.provider for p in presets}
        if unknown:
            raise SystemExit(f"unknown provider(s): {', '.join(sorted(unknown))}")
        presets = [p for p in presets if p.provider in wanted]
    if args.model:
        presets = [p for p in presets if args.model in p.model]
    return presets


def print_table(results: list[Result]) -> None:
    width = max(len(r.model) for r in results)
    print(f"{'provider':<10} {'model':<{width}}  {'ping':<4}  {'agent':<5}  {'secs':>5}  detail")
    print("-" * (width + 40))
    for r in results:
        detail = r.agent_detail if r.agent in (FAIL, WARN) else r.ping_detail
        if r.ping == FAIL:
            detail = r.ping_detail
        print(f"{r.provider:<10} {r.model:<{width}}  {r.ping:<4}  {r.agent:<5}  {r.seconds:>5}  {detail}")


def print_utility_table(results: list[Result]) -> None:
    rows = [r for r in results if r.utility]
    if not rows:
        return
    names = [c[0] for c in UTILITY_CALLS]
    width = max(len(r.model) for r in rows)
    print(f"\nside calls (max_tokens: " + ", ".join(f"{c[0]}={c[2]}" for c in UTILITY_CALLS) + ")")
    print(f"{'model':<{width}}  " + "  ".join(f"{n:<16}" for n in names))
    for r in rows:
        cells = []
        for n in names:
            u = r.utility.get(n, {})
            status = u.get("status", "-")
            tokens = u.get("completion_tokens")
            reasoning = u.get("reasoning_tokens")
            extra = f" {tokens}t" if tokens is not None else ""
            if reasoning:
                extra += f"/r{reasoning}"
            cells.append(f"{status + extra:<16}")
        print(f"{r.model:<{width}}  " + "  ".join(cells))
    for r in rows:
        for n, u in r.utility.items():
            if u["status"] == "ERROR":
                print(f"  {r.model} {n}: {u['detail']}")


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    presets = select(parse_presets() + args.extra_model, args)

    if args.list:
        for p in presets:
            if p.provider in KEYLESS_PROVIDERS:
                key = "no key needed"
            else:
                key = "key set" if api_key_for(p.provider) else f"no key ({' / '.join(KEY_ENV[p.provider])})"
            print(f"{p.provider:<10} {p.model:<42} {args.api_base.get(p.provider, p.endpoint) or '(provider default)':<42} {key}")
        print(f"\n{len(presets)} presets")
        return 0

    ollama_cache: dict = {}
    with ThreadPoolExecutor(max_workers=max(1, args.concurrency)) as pool:
        results = list(pool.map(lambda p: validate(p, args, ollama_cache), presets))

    if args.layers & {"ping", "agent"}:
        print_table(results)
    print_utility_table(results)
    counts = {status: 0 for status in (PASS, WARN, FAIL, SKIP)}
    for r in results:
        worst = FAIL if FAIL in (r.ping, r.agent) else WARN if WARN in (r.ping, r.agent) else SKIP if r.ping == SKIP and r.agent == SKIP else PASS
        counts[worst] += 1
    if args.layers & {"ping", "agent"}:
        print("\n" + "  ".join(f"{k} {v}" for k, v in counts.items()))

    if args.json:
        payload = [{k: v for k, v in asdict(r).items() if k != "secrets"} for r in results]
        args.json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"report written to {args.json}")
    return 1 if counts[FAIL] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
