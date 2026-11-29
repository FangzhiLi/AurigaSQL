"""Ollama address rules and per-call options. Pure functions, no I/O."""
import json
import logging
import socket
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

DEFAULT_OLLAMA_BASE = "http://localhost:11434"
OLLAMA_CLOUD_BASE = "https://ollama.com"
OLLAMA_NUM_CTX = 16384
OLLAMA_KEEP_ALIVE = "30m"

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_CLOUD_HOSTS = {"ollama.com", "www.ollama.com"}
_PREFIX = "ollama_chat/"

OLLAMA_TOOL_PROBE = {
    "type": "function",
    "function": {
        "name": "ping",
        "description": "Connection check",
        "parameters": {"type": "object", "properties": {}},
    },
}


def _clean(url: str) -> str:
    url = (url or "").strip().lower().rstrip("/")
    if url.endswith("/api"):
        url = url[: -len("/api")]
    return url.rstrip("/")


def _hostname(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def normalize_ollama_base(url: str) -> str:
    url = _clean(url)
    if not url:
        return DEFAULT_OLLAMA_BASE
    parts = urlsplit(url)
    if parts.hostname in _LOCAL_HOSTS:
        return f"{parts.scheme or 'http'}://localhost" + (f":{parts.port}" if parts.port else "")
    return url


def is_ollama_cloud(url: str) -> bool:
    return _hostname(_clean(url)) in _CLOUD_HOSTS


def is_remote_ollama_name(model: str) -> bool:
    name = model[len(_PREFIX):] if model.startswith(_PREFIX) else model
    return name.endswith(":cloud") or name.endswith("-cloud")


def is_local_ollama_model(model: str, api_base: str) -> bool:
    return (
        model.startswith(_PREFIX)
        and not is_ollama_cloud(api_base)
        and not is_remote_ollama_name(model)
    )


def ollama_call_options(model: str, api_base: str) -> dict:
    if is_local_ollama_model(model, api_base):
        return {"num_ctx": OLLAMA_NUM_CTX, "keep_alive": OLLAMA_KEEP_ALIVE}
    return {}


def warn_if_near_context_limit(model: str, api_base: str, response: Any) -> None:
    """Log a warning when a local Ollama prompt nearly fills the context window."""
    if not is_local_ollama_model(model, api_base):
        return
    tokens = getattr(getattr(response, "usage", None), "prompt_tokens", None)
    if isinstance(tokens, (int, float)) and tokens >= 0.9 * OLLAMA_NUM_CTX:
        logger.warning(
            "Ollama prompt used %s of %s context tokens for %s; older context may be cut off.",
            tokens, OLLAMA_NUM_CTX, model,
        )


class OllamaLoadError(Exception):
    """Ollama is reachable but refused to load the model (HTTP error). Not an OSError."""

    def __init__(self, status: int, reason: str):
        super().__init__(f"HTTP {status}: {reason}")
        self.status = status
        self.reason = reason


def preload_ollama_model(model: str, api_base: str, api_key: str = "", timeout: float = 120) -> None:
    """Load a model into Ollama's memory with the same options chat uses.

    Raises TimeoutError if loading takes longer than `timeout`, OSError if Ollama is unreachable,
    OllamaLoadError if Ollama answers with an HTTP error.
    """
    name = model[len(_PREFIX):] if model.startswith(_PREFIX) else model
    body = json.dumps(
        {"model": name, "keep_alive": OLLAMA_KEEP_ALIVE, "options": {"num_ctx": OLLAMA_NUM_CTX}}
    ).encode()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        f"{normalize_ollama_base(api_base)}/api/generate", data=body, headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", "replace").strip()
        except Exception:
            pass
        reason = raw
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and isinstance(parsed.get("error"), str):
                reason = parsed["error"]
        except ValueError:
            pass
        raise OllamaLoadError(exc.code, reason[:200]) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise TimeoutError(str(exc.reason)) from exc
        raise OSError(str(exc.reason)) from exc
    except socket.timeout as exc:
        raise TimeoutError(str(exc)) from exc
