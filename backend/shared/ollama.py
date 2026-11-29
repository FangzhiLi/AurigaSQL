"""Ollama address rules, per-call options, and the HTTP calls behind setup: the model probe and the preload."""
import json
import logging
import socket
import time
from concurrent.futures import ThreadPoolExecutor, wait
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
    if url and "://" not in url:
        url = "http://" + url
    if url.endswith("/api"):
        url = url[: -len("/api")]
    return url.rstrip("/")


def _hostname(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def ollama_transport_base(url: str) -> str:
    """The base to send requests to: the address as typed (case, path, userinfo, port, host all kept),
    minus surrounding whitespace, trailing "/" and a trailing "/api", with "http://" added when no scheme
    is given. Chat (LiteLLM) uses the saved base as is, so the probe and preload must not rewrite it."""
    url = (url or "").strip().rstrip("/")
    if url.lower().endswith("/api"):
        url = url[: -len("/api")]
    url = url.rstrip("/")
    if not url:
        return DEFAULT_OLLAMA_BASE
    if "://" not in url:
        url = "http://" + url
    return url


def normalize_ollama_base(url: str) -> str:
    """A comparison key for two addresses (mode detection, key reuse). Never send requests to it.

    Lower-cased; local hosts become "localhost" and www.ollama.com becomes ollama.com, keeping port and path.
    """
    url = _clean(url)
    if not url:
        return DEFAULT_OLLAMA_BASE
    try:
        parts = urlsplit(url)
        if parts.hostname in _LOCAL_HOSTS:
            host = "localhost"
        elif parts.hostname == "www.ollama.com":
            host = "ollama.com"
        else:
            return url
        port = f":{parts.port}" if parts.port else ""
        return f"{parts.scheme or 'http'}://{host}{port}{parts.path.rstrip('/')}"
    except ValueError:
        pass
    return url


def _display_address(base: str) -> str:
    """host[:port]/path for messages; userinfo (which may hold a password) is left out."""
    rest = base.split("://", 1)[-1]
    netloc, slash, path = rest.partition("/")
    return netloc.rsplit("@", 1)[-1] + slash + path


def reusable_saved_key(profile: Any, provider: str, api_base: str) -> str:
    """The profile's saved key, but only for the address it was saved with. Ollama profiles only."""
    if (
        profile is not None
        and profile.provider == provider
        and normalize_ollama_base(profile.api_base) == normalize_ollama_base(api_base)
    ):
        return profile.api_key
    return ""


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Declines every redirect, so the 3xx surfaces as an HTTPError and headers (the key) are never re-sent."""

    def redirect_request(self, *_args, **_kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class OllamaRedirectError(Exception):
    """Ollama answered with a 3xx. The redirect was not followed. Not an OSError."""

    def __init__(self, base: str, status: int, location: str, secret: str = ""):
        self.status = status
        self.message = f"Ollama at {_display_address(base)} redirected the request. Enter the final address instead."
        self.detail = f"HTTP {status}, Location: {location}"
        if secret:
            self.detail = self.detail.replace(secret, "[redacted]")
        super().__init__(self.detail)


def _redirect_error(exc: urllib.error.HTTPError, url: str, secret: str) -> OllamaRedirectError:
    base = url.split("/api/", 1)[0]
    return OllamaRedirectError(base, exc.code, exc.headers.get("Location", "") if exc.headers else "", secret)


def preload_ollama_model(model: str, api_base: str, api_key: str = "", timeout: float = 120) -> None:
    """Load a model into Ollama's memory with the same options chat uses.

    Raises TimeoutError if loading takes longer than `timeout`, OSError if Ollama is unreachable,
    OllamaRedirectError if it answers with a 3xx (never followed), OllamaLoadError for any other HTTP error.
    """
    name = model[len(_PREFIX):] if model.startswith(_PREFIX) else model
    body = json.dumps(
        {"model": name, "keep_alive": OLLAMA_KEEP_ALIVE, "options": {"num_ctx": OLLAMA_NUM_CTX}}
    ).encode()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        f"{ollama_transport_base(api_base)}/api/generate", data=body, headers=headers, method="POST"
    )
    try:
        with _OPENER.open(request, timeout=timeout) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise _redirect_error(exc, request.full_url, api_key) from exc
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


def _http_json(method: str, url: str, body: dict | None, headers: dict, timeout: float) -> tuple[int, Any]:
    """Single urllib seam for the probe. Returns (status, parsed_json_or_None).

    HTTP error statuses are returned, not raised. Raises OllamaRedirectError for a 3xx (never followed),
    TimeoutError or OSError otherwise.
    """
    data = json.dumps(body).encode() if body is not None else None
    request_headers = dict(headers)
    if data is not None:
        request_headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)

    def parse(raw: bytes) -> Any:
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            return None

    try:
        with _OPENER.open(request, timeout=timeout) as resp:
            return resp.status, parse(resp.read())
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            secret = request_headers.get("Authorization", "").removeprefix("Bearer ")
            raise _redirect_error(exc, url, secret) from exc
        raw = b""
        try:
            raw = exc.read()
        except Exception:
            pass
        return exc.code, parse(raw)
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise TimeoutError(str(exc.reason)) from exc
        raise OSError(str(exc.reason)) from exc
    except socket.timeout as exc:
        raise TimeoutError(str(exc)) from exc


def _model_entry(item: dict, tools: bool | None) -> dict:
    name = item.get("name") or item.get("model") or ""
    size = item.get("size")
    return {
        "name": name,
        "size_bytes": size if isinstance(size, int) else 0,
        "tools": tools,
        "remote": is_remote_ollama_name(name),
    }


def _tag_items(payload: Any) -> list[dict]:
    items = payload.get("models") if isinstance(payload, dict) else None
    return [i for i in items or [] if isinstance(i, dict) and (i.get("name") or i.get("model"))]


def probe_ollama(api_base: str, api_key: str = "", deadline_s: float = 6.0) -> dict:
    """Report whether Ollama is reachable, and which models it has and whether they support tools."""
    started = time.monotonic()
    key = (api_key or "").strip()
    base = ollama_transport_base(api_base)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    result = {"reachable": False, "version": "", "models": [], "message": "", "detail": ""}

    def scrub(exc: BaseException) -> str:
        text = str(exc)
        return text.replace(key, "[redacted]") if key else text

    def remaining() -> float:
        return max(0.05, deadline_s - (time.monotonic() - started))

    if is_ollama_cloud(base):
        if not key:
            result["message"] = "Enter your Ollama API key to see models."
            return result
        # The typed Cloud address, but a key never goes over plain http (a missing scheme defaults to http).
        cloud_base = base if base.lower().startswith("https://") else OLLAMA_CLOUD_BASE
        try:
            status, payload = _http_json("GET", f"{cloud_base}/api/tags", None, headers, min(3, remaining()))
        except OllamaRedirectError as exc:
            result["message"], result["detail"] = exc.message, exc.detail
            return result
        except (TimeoutError, OSError) as exc:
            result["message"] = "Could not reach ollama.com. Check your network connection."
            result["detail"] = scrub(exc)
            return result
        if status in (401, 403):
            result["message"] = "Ollama rejected the API key. Check that it is copied in full and still active."
            return result
        if status != 200:
            result["message"] = "Ollama Cloud could not list models. Try again in a moment."
            result["detail"] = f"HTTP {status}"
            return result
        result["reachable"] = True
        result["models"] = [_model_entry(i, None) for i in _tag_items(payload)]
        return result

    unreachable = f"Ollama isn't running at {_display_address(base)}. Start Ollama, then check again."
    try:
        status, payload = _http_json("GET", f"{base}/api/version", None, headers, min(2, remaining()))
    except OllamaRedirectError as exc:
        result["message"], result["detail"] = exc.message, exc.detail
        return result
    except (TimeoutError, OSError) as exc:
        result["message"] = unreachable
        result["detail"] = scrub(exc)
        return result
    if status != 200:
        result["message"] = unreachable
        result["detail"] = f"HTTP {status}"
        return result
    result["reachable"] = True
    if isinstance(payload, dict) and isinstance(payload.get("version"), str):
        result["version"] = payload["version"]

    try:
        status, payload = _http_json("GET", f"{base}/api/tags", None, headers, min(3, remaining()))
        if status != 200:
            raise OSError(f"HTTP {status}")
    except OllamaRedirectError as exc:
        result["reachable"] = False
        result["version"] = ""
        result["message"], result["detail"] = exc.message, exc.detail
        return result
    except (TimeoutError, OSError) as exc:
        result["message"] = "Ollama is running, but its model list could not be read. Check again in a moment."
        result["detail"] = scrub(exc)
        return result
    items = _tag_items(payload)
    if not items:
        return result

    def show(item: dict) -> bool | None | str:
        name = item.get("name") or item.get("model")
        try:
            status, info = _http_json(
                "POST", f"{base}/api/show", {"model": name, "name": name}, headers, min(3, remaining())
            )
        except (TimeoutError, OSError, OllamaRedirectError):
            return None
        caps = info.get("capabilities") if status == 200 and isinstance(info, dict) else None
        if not isinstance(caps, list):
            return None
        if "completion" not in caps:
            return "drop"
        return "tools" in caps

    executor = ThreadPoolExecutor(max_workers=4)
    try:
        futures = [executor.submit(show, item) for item in items]
        wait(futures, timeout=remaining())
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    for item, future in zip(items, futures):
        tools = None
        if future.done() and not future.cancelled() and future.exception() is None:
            tools = future.result()
        if tools == "drop":
            continue
        result["models"].append(_model_entry(item, tools))
    return result
