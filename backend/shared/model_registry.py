"""Selectable LLM model registry.

Resolves frontend-facing model ids to LiteLLM runtime specs.
Primary source is the local JSON profile store.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Literal, Optional

from shared.ollama import is_ollama_cloud, ollama_transport_base
from shared.llm_profile_store import StoredProfile, default_model_id_from_store, list_user_profiles
from shared.users import User, require_user

ProviderName = Literal["openai", "gemini", "zai", "anthropic", "minimax", "xai", "kimi", "ollama", "other"]

MODEL_DISPLAY_NAMES = {
    "openai/gpt-6.2-astra": "GPT-6.2 Astra",
    "openai/gpt-6.2-sol": "GPT-6.2 Sol",
    "openai/gpt-6.1-terra": "GPT-6.1 Terra",
    "openai/gpt-6-luna": "GPT-6 Luna",
    "openai/gpt-5.5": "GPT-5.5",
    "openai/gpt-5.5-pro": "GPT-5.5 Pro",
    "openai/gpt-5.4": "GPT-5.4",
    "openai/gpt-5.4-pro": "GPT-5.4 Pro",
    "openai/gpt-5.4-mini": "GPT-5.4 Mini",
    "gemini/gemini-4-carbon": "Gemini 4 Carbon",
    "gemini/gemini-4-neon": "Gemini 4 Neon",
    "gemini/gemini-4-hydrogen": "Gemini 4 Hydrogen",
    "gemini/gemini-4-argon": "Gemini 4 Argon",
    "gemini/gemini-3.8-flash": "Gemini 3.8 Flash",
    "gemini/gemini-3.6-flash": "Gemini 3.6 Flash",
    "gemini/gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite",
    "gemini/gemini-3.1-pro-preview": "Gemini 3.1 Pro",
    "gemini/gemini-3-flash-preview": "Gemini 3 Flash",
    "gemini/gemini-3.1-flash-lite": "Gemini 3.1 Flash-Lite",
    "openai/glm-5.4": "GLM-5.4",
    "openai/glm-5.3": "GLM-5.3",
    "openai/glm-5.3-flash": "GLM-5.3 Flash",
    "openai/glm-5.2": "GLM-5.2",
    "claude-fable-5-2": "Claude Fable 5.2",
    "claude-opus-5-5": "Claude Opus 5.5",
    "claude-sonnet-5-5": "Claude Sonnet 5.5",
    "claude-haiku-5-5": "Claude Haiku 5.5",
    "claude-fable-5-1": "Claude Fable 5.1",
    "claude-opus-5": "Claude Opus 5",
    "claude-fable-5": "Claude Fable 5",
    "claude-opus-4-8": "Claude Opus 4.8",
    "claude-sonnet-5": "Claude Sonnet 5",
    "claude-haiku-4-5": "Claude Haiku 4.5",
    "claude-opus-4-7": "Claude Opus 4.7",
    "claude-opus-4-6": "Claude Opus 4.6",
    "claude-sonnet-4-6": "Claude Sonnet 4.6",
    "claude-opus-4-5": "Claude Opus 4.5",
    "minimax/MiniMax-M3.1-Flash": "MiniMax M3.1 Flash",
    "minimax/MiniMax-M3": "MiniMax M3",
    "xai/grok-4.7": "Grok 4.7",
    "xai/grok-4.6": "Grok 4.6",
    "xai/grok-4.5": "Grok 4.5",
    "xai/grok-4.3": "Grok 4.3",
    "xai/grok-4.20-0309-reasoning": "Grok 4.20 Reasoning",
    "xai/grok-4.20-0309-non-reasoning": "Grok 4.20 Non-Reasoning",
    "openai/kimi-k3.1-pro": "Kimi K3.1 Pro",
    "openai/kimi-k3.1-pro-highspeed": "Kimi K3.1 Pro Highspeed",
    "openai/kimi-k3": "Kimi K3",
    "openai/Qwen3.5-2B-Q4_K_M": "Local Model · Qwen3.5 2B",
}


@dataclass(frozen=True)
class ModelSpec:
    id: str
    label: str
    provider: ProviderName
    litellm_model: str
    max_tokens: int = 64000
    api_key: str = ""
    api_base: str = ""
    enabled: bool = True
    source: str = "user"
    available: bool = True
    read_only: bool = False
    # On a shared server: whether this is the person's own model, or the admin's, whose address and
    # errors stay with the admin.
    personal: bool = False
    shared: bool = False


def display_label_for_model(model_name: str, fallback: str) -> str:
    return MODEL_DISPLAY_NAMES.get(model_name, fallback)

def _build_specs(profiles: List[StoredProfile], *, personal: bool = False, shared: bool = False) -> List[ModelSpec]:
    specs: List[ModelSpec] = []
    for profile in profiles:
        api_key = profile.api_key.strip()
        api_base = profile.api_base.strip()
        if profile.provider == "ollama":
            available = bool(api_base) and (bool(api_key) or not is_ollama_cloud(api_base))
        elif profile.provider == "other":
            available = bool(api_base)
        else:
            available = bool(api_key)
        specs.append(
            ModelSpec(
                id=profile.id,
                label=display_label_for_model(profile.model, profile.label),
                provider=profile.provider,
                litellm_model=profile.model,
                api_key=api_key,
                api_base=api_base,
                enabled=profile.enabled,
                source=profile.source,
                available=available,
                personal=personal,
                shared=shared,
            )
        )
    return specs


def all_specs(user: Optional[User] = None) -> List[ModelSpec]:
    """The models this person can use: on a shared server, the admin's and then their own."""
    user = require_user(user)
    if user is None:
        return _build_specs(list_user_profiles())
    return _build_specs(list_user_profiles(), shared=True) + _build_specs(list_user_profiles(user), personal=True)


def default_model_id(user: Optional[User] = None) -> str:
    user = require_user(user)
    specs = all_specs(user)
    by_id = {spec.id: spec for spec in specs}
    for stored in ([default_model_id_from_store(user)] if user else []) + [default_model_id_from_store()]:
        spec = by_id.get(stored)
        if spec and spec.enabled and spec.available:
            return spec.id
    active = [spec for spec in specs if spec.enabled and spec.available]
    if active:
        return active[0].id
    return specs[0].id if specs else ""


def get_spec(model_id: Optional[str], user: Optional[User] = None) -> ModelSpec:
    specs = all_specs(user)
    by_id = {spec.id: spec for spec in specs}
    if model_id and model_id in by_id:
        return by_id[model_id]
    default_id = default_model_id(user)
    if default_id and default_id in by_id:
        return by_id[default_id]
    if specs:
        return specs[0]
    raise ValueError("No configured models. Open LLM Configure and add a model first.")


# Sent when a model has no key. For a person's own model on a shared server it must always be sent:
# without a key LiteLLM takes one from the server's environment and sends it to their address.
NO_KEY = "not-needed"


def personal_call_kwargs(model: str) -> dict:
    """For a person's own model on a shared server. LiteLLM works out the provider of a bare
    "claude-…" name from the address, and for some addresses then sends the server's own key."""
    return {"custom_llm_provider": "anthropic"} if model.startswith("claude-") else {}


def resolve_credentials(spec: ModelSpec) -> dict:
    out: dict = {}
    if spec.api_base:
        # LiteLLM chat appends /api/chat itself, so a saved ".../api" must not reach it.
        is_ollama_chat = spec.provider == "ollama" and spec.litellm_model.startswith("ollama_chat/")
        out["api_base"] = ollama_transport_base(spec.api_base) if is_ollama_chat else spec.api_base
    if spec.api_key:
        out["api_key"] = spec.api_key
    elif spec.personal:
        out["api_key"] = NO_KEY
    elif spec.provider == "other" and spec.api_base and spec.litellm_model.startswith("openai/"):
        out["api_key"] = NO_KEY
    if spec.personal:
        out.update(personal_call_kwargs(spec.litellm_model))
    return out


def catalog_payload(user: Optional[User] = None) -> dict:
    return {
        "models": [
            {
                "id": spec.id,
                "label": spec.label,
                "model": spec.litellm_model,
                "provider": spec.provider,
                "available": bool(spec.enabled and spec.available),
            }
            for spec in all_specs(user)
        ],
        "default": default_model_id(user),
    }
