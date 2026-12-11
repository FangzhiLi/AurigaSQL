"""Make LiteLLM calls work across providers, and explain their failures to users.

Every call site that talks to a user-configured model goes through these helpers:

- ``llm_call_kwargs`` adds ``drop_params=True`` so models that reject a setting, such as
  temperature=0 on reasoning models, run with their default instead of failing. Short side
  calls (connection test, title, data-source routing...) also ask reasoning models to think
  less, so a small ``max_tokens`` is not spent entirely on reasoning.
- ``completion_text`` reads the reply text; thinking models return ``None`` content when
  they run out of tokens before writing any, and some leave their reasoning in front of a
  ``</think>`` tag, which is dropped.
- ``friendly_llm_error`` turns a LiteLLM exception into a sentence a user can act on.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional
from urllib.parse import urlparse

import litellm

from shared.ollama import is_local_ollama_model, ollama_call_options
from shared.users import desktop_app

PROVIDER_LABELS = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Gemini",
    "zai": "Z.ai",
    "minimax": "MiniMax",
    "xai": "xAI",
    "kimi": "Kimi",
    "ollama": "Ollama",
}
_PREFIX_PROVIDERS = {"gemini": "gemini", "xai": "xai", "minimax": "minimax", "ollama_chat": "ollama", "anthropic": "anthropic"}


class UserFacingLLMError(RuntimeError):
    """An LLM call failed; ``user_message`` is safe to show as is. The raw error is ``__cause__``."""

    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


_OPEN_THINK = "<think>"
_CLOSE_THINK = "</think>"


def _strip_reasoning(text: str, *, strip_orphan_think: bool) -> str:
    """Drop chain of thought that a model left in front of its answer (``text`` is stripped).

    A block that opens with ``<think>`` at the very start is always dropped. A bare ``</think>``
    with no opening tag is reasoning only on local Ollama, whose qwen3 template opens the block in
    the prompt and ignores ``think: false``; elsewhere it may be part of the answer, so callers opt in.
    """
    close = text.find(_CLOSE_THINK)
    if close == -1:
        return text
    if text.startswith(_OPEN_THINK) or (strip_orphan_think and _OPEN_THINK not in text[:close]):
        return text[close + len(_CLOSE_THINK):]
    return text


def completion_text(response: Any, *, strip_orphan_think: bool = False) -> str:
    content = (response.choices[0].message.content or "").strip()
    return _strip_reasoning(content, strip_orphan_think=strip_orphan_think).strip()


def _is_anthropic(model: str) -> bool:
    return model.startswith(("claude-", "anthropic/"))


def llm_call_kwargs(model: str, *, side_call: bool = False, api_base: str = "") -> dict[str, Any]:
    kwargs: dict[str, Any] = {"drop_params": True}
    if is_local_ollama_model(model, api_base):
        kwargs.update(ollama_call_options(model, api_base))
        if side_call:
            # LiteLLM passes reasoning_effort through for gpt-oss, which accepts only low/medium/high.
            name = model[len("ollama_chat/"):]
            kwargs["reasoning_effort"] = "low" if name.startswith("gpt-oss") else "none"
    elif side_call and model.startswith("openai/glm-"):
        # Z.ai GLM thinks for hundreds of tokens even on a title, and LiteLLM does not know it
        # reasons, so reasoning_effort would be dropped. Z.ai's own switch turns it off.
        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}
    elif side_call and not _is_anthropic(model):
        try:
            reasoning = litellm.supports_reasoning(model=model)
        except Exception:
            reasoning = False
        if reasoning:
            kwargs["reasoning_effort"] = "low"
    return kwargs


# ---------------------------------------------------------------- errors

def _provider_label(provider: Optional[str], model: str, api_base: str) -> str:
    if not provider:
        if _is_anthropic(model):
            provider = "anthropic"
        else:
            provider = _PREFIX_PROVIDERS.get(model.split("/", 1)[0], "")
    if provider in PROVIDER_LABELS:
        return PROVIDER_LABELS[provider]
    host = urlparse(api_base).netloc if api_base else ""
    return host or "The model provider"


def _model_name(model: str) -> str:
    return model.split("/", 1)[1] if "/" in model else model


def _provider_message(exc: BaseException) -> str:
    """The provider's own reason, without LiteLLM's class-name prefixes or a JSON wrapper."""
    text = " ".join(str(getattr(exc, "message", None) or exc).split())
    while True:
        stripped = re.sub(r"^(litellm\.)?[A-Za-z]+(Error|Exception)\s*[:\-]\s*", "", text)
        if stripped == text:
            break
        text = stripped
    start = text.find("{")
    if start != -1:
        try:
            body = json.loads(text[start:])
            err = body.get("error", body)
            if isinstance(err, dict):
                err = err.get("message") or err.get("error") or ""
            if isinstance(err, str) and err:
                text = err
        except ValueError:
            pass
    return text if len(text) <= 240 else text[:237] + "..."


_CONNECTION_FAILURE = re.compile(
    r"^connection error\.?$|connection refused|failed to establish|name or service not known|nodename nor servname", re.I
)
_BAD_KEY = re.compile(r"(incorrect|invalid|wrong).{0,20}api[ _-]?key|api[ _-]?key.{0,20}(invalid|incorrect|not valid)", re.I)


def friendly_llm_error(
    exc: BaseException,
    *,
    provider: Optional[str] = None,
    model: str = "",
    api_base: str = "",
    shared: bool = False,
) -> str:
    """`shared` is for a model the admin of a shared server set up: the person reading the message
    can't fix its settings, and must not learn its address or the provider's own text."""
    if shared and not desktop_app():
        api_base = ""
    who = _provider_label(provider, model, api_base)
    name = _model_name(model)
    reason = _provider_message(exc)

    if "does not support tools" in reason:
        return f'"{name}" can\'t use tools, so it can\'t look up tables or run SQL. Pick a model that supports tools.'
    if isinstance(exc, litellm.ContextWindowExceededError):
        return f'The conversation is too long for "{name}". Start a new chat or pick a model with a larger context window.'
    if isinstance(exc, litellm.UnsupportedParamsError):
        return f'"{name}" does not accept one of the settings AurigaSQL sends. Try a different model.'
    if shared and not desktop_app() and not isinstance(exc, (litellm.RateLimitError, litellm.Timeout)):
        return f'The shared model "{name}" isn\'t working right now. Try another model, or ask your AurigaSQL admin to check it.'
    if isinstance(exc, litellm.AuthenticationError) or (isinstance(exc, litellm.BadRequestError) and _BAD_KEY.search(reason)):
        return f"{who} rejected the API key. Check that it is copied in full and still active."
    if isinstance(exc, litellm.PermissionDeniedError):
        return f'This API key is not allowed to use "{name}" on {who}. Check the key\'s permissions or your plan.'
    if isinstance(exc, litellm.NotFoundError):
        return f'{who} could not find the model "{name}". It may be misspelled, retired, or not available to your account.'
    if isinstance(exc, litellm.RateLimitError):
        return f"{who} rate limit or quota reached. Wait a minute and try again, or check your plan's usage limits."
    if isinstance(exc, litellm.Timeout):
        return f"{who} did not respond in time. Check your network connection and try again."
    # LiteLLM reports a refused connection to an OpenAI-compatible URL as a 500 "Connection error."
    if isinstance(exc, litellm.APIConnectionError) or _CONNECTION_FAILURE.search(reason):
        where = api_base or who
        return f"Could not reach {where}. Check the endpoint URL and your network connection."
    if isinstance(exc, (litellm.ServiceUnavailableError, litellm.InternalServerError)) or (
        isinstance(exc, litellm.APIError) and (getattr(exc, "status_code", 0) or 0) >= 500
    ):
        return f"{who} is having trouble right now. Try again in a moment."
    if isinstance(exc, litellm.BadRequestError):
        return f"{who} rejected the request: {reason}"
    return f"Something went wrong while calling {who}: {reason}"
