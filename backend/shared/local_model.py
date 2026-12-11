"""The local Qwen model: its file, its llama-server process and the saved model that points at it.

The desktop app brings the file along and starts the server by itself. From source, Settings
downloads the file first. Either way there is one server, started when it is first needed.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from shared import local_model_download as download
from shared.config import RESOURCE_ROOT, RUNTIME_ROOT
from shared.llm_profile_store import StoredProfile, create_profile, list_user_profiles, set_default_profile, update_profile
from shared.users import desktop_app

logger = logging.getLogger(__name__)

LABEL = "Local Model · Qwen3.5 2B"
PROVIDER = "other"
NAME = "openai/Qwen3.5-2B-Q4_K_M"
FILENAME = "Qwen3.5-2B-Q4_K_M.gguf"
CONTEXT_TOKENS = 32_768
PREFERRED_PORT = int(os.getenv("AURIGASQL_LOCAL_MODEL_PORT", "").strip() or 6021)
# Loading takes seconds from a warm disk and can take a minute or two the first time.
LOAD_TIMEOUT_SECS = 180
NOT_WORKING = "The local model couldn't start on this computer. Choose another model in Settings."

# One server at a time; whoever holds this is starting or stopping it.
_lock = threading.RLock()
_process: subprocess.Popen[bytes] | None = None
_key = secrets.token_urlsafe(24)
_port = 0


def is_local(model: str, api_base: str) -> bool:
    return model == NAME and api_base == _api_base()


def model_path() -> Path:
    bundled = os.getenv("AURIGASQL_LOCAL_MODEL_PATH", "").strip()
    return Path(bundled) if bundled else RUNTIME_ROOT / "models" / "qwen3.5-2b" / FILENAME


def _pid_path() -> Path:
    return RUNTIME_ROOT / "local-model.pid"


def _free_port() -> int:
    for port in (PREFERRED_PORT, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", port))
                return probe.getsockname()[1]
            except OSError:
                continue
    raise OSError("no free port")


def _api_base() -> str:
    """Fixed for as long as this backend runs, so the saved model stays right when the server restarts."""
    global _port
    if not _port:  # checked first without the lock, which start() holds while the model loads
        with _lock:
            if not _port:
                _clear_leftover()
                _port = _free_port()
    return f"http://127.0.0.1:{_port}/v1"


def _server_path() -> Path:
    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    configured = os.getenv("AURIGASQL_LLAMA_SERVER_PATH", "").strip()
    candidates = [Path(configured).expanduser()] if configured else []
    candidates.append(RESOURCE_ROOT / "llama.cpp" / name)
    candidates.append(Path(__file__).resolve().parents[2] / "frontend" / "electron-resources" / "llama.cpp" / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("llama-server was not found. See \"Local model\" in README.md.")


def _program_of(pid: int) -> str:
    """The program file a process runs, or "" if there is no such process."""
    if sys.platform == "win32":
        command = ["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {pid} -ErrorAction SilentlyContinue).Path"]
    else:
        command = ["ps", "-ww", "-p", str(pid), "-o", "args="]
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=20, **_no_window()).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _clear_leftover() -> None:
    """Stop the server of an earlier run that was killed before it could stop it itself."""
    path = _pid_path()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        pid, program = int(saved["pid"]), str(saved["program"])
    except (OSError, ValueError, KeyError, TypeError):
        return
    if program and program in _program_of(pid):
        try:
            os.kill(pid, 15)
            time.sleep(1)
        except OSError:
            pass
    path.unlink(missing_ok=True)


def _no_window() -> dict[str, Any]:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def running(timeout: float = 2.0) -> bool:
    """Whether our own server is up with the model loaded. The key tells it apart from another program."""
    if not _port:
        return False
    request = urllib.request.Request(f"{_api_base()}/models", headers={"Authorization": f"Bearer {_key}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status == 200
    except (OSError, ValueError):
        return False


def _launch(*, gpu: bool) -> bool:
    global _process
    _api_base()  # picks the port
    program = _server_path()
    log_path = RUNTIME_ROOT / "logs" / "local-model.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(program), "-m", str(model_path()), "--host", "127.0.0.1", "--port", str(_port),
        "--ctx-size", str(CONTEXT_TOKENS), "--parallel", "1",
        # It defaults to 8 GB of old prompts, and thinking sends a model this small round in circles.
        "--cache-ram", "512", "--reasoning", "off",
        *([] if gpu else ["--device", "none"]),
    ]
    env = {**os.environ, "LLAMA_API_KEY": _key}
    if getattr(sys, "frozen", False):  # PyInstaller points this at our own libraries, which are not for other programs
        env.pop("LD_LIBRARY_PATH", None)
    with open(log_path, "wb") as log:
        _process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, cwd=str(program.parent), env=env,
            **_no_window(),
        )
    _pid_path().write_text(json.dumps({"pid": _process.pid, "program": str(program)}), encoding="utf-8")
    deadline = time.monotonic() + LOAD_TIMEOUT_SECS
    while time.monotonic() < deadline:
        if _process.poll() is not None:
            logger.warning("llama-server stopped while loading (gpu=%s, code=%s); see %s", gpu, _process.returncode, log_path)
            return False
        if running(timeout=1.0):
            return True
        time.sleep(0.25)
    logger.warning("llama-server did not finish loading in %s seconds (gpu=%s)", LOAD_TIMEOUT_SECS, gpu)
    stop()
    return False


_gpu_works = True


def start() -> None:
    """Return once the model answers. Tries the graphics card first, then the processor alone."""
    global _gpu_works
    with _lock:
        if _process is not None and _process.poll() is None and running():
            return
        stop()
        if not model_path().is_file():
            raise FileNotFoundError("The local model isn't downloaded yet.")
        if _gpu_works and _launch(gpu=True):
            return
        _gpu_works = False
        if not _launch(gpu=False):
            raise RuntimeError(NOT_WORKING)


def stop() -> None:
    global _process
    with _lock:
        process, _process = _process, None
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        _pid_path().unlink(missing_ok=True)


atexit.register(stop)


def _saved() -> StoredProfile | None:
    return next((p for p in list_user_profiles() if p.provider == PROVIDER and p.model == NAME), None)


def save_profile(*, make_default: bool) -> StoredProfile:
    """The saved model for this run's address and key. It is the app's own, so every signed-in person gets it."""
    existing = _saved()
    if existing:
        profile = update_profile(existing.id, label=LABEL, api_key=_key, api_base=_api_base(), enabled=make_default or None)
    else:
        profile = create_profile(label=LABEL, provider=PROVIDER, model=NAME, api_key=_key, api_base=_api_base(), enabled=True)
    if make_default:
        set_default_profile(profile.id)
    return profile


def prepare() -> None:
    """At startup: point the saved model at this run. The desktop app also loads it, in the background."""
    if not model_path().is_file():
        return
    if desktop_app():
        save_profile(make_default=False)  # the first saved model is the default anyway; a later choice stays
        threading.Thread(target=_start_quietly, name="aurigasql-local-model", daemon=True).start()
    elif _saved():
        save_profile(make_default=False)


def _start_quietly() -> None:
    try:
        start()
    except (OSError, RuntimeError) as exc:
        logger.warning("The local model is not running: %s", exc)


def status() -> dict[str, Any]:
    path = model_path()
    downloaded = path.is_file()
    state = download.progress()
    size = path.stat().st_size if downloaded else int(state["bytes_downloaded"])
    total = size if downloaded else int(state["total_bytes"] or download.SIZE_BYTES)
    speed = float(state["speed_bps"])
    saved = _saved()
    return {
        "label": LABEL,
        "provider": PROVIDER,
        "model": NAME,
        "api_base": _api_base(),
        "model_url": download.URL,
        "model_path": str(path),
        "downloaded": downloaded,
        "downloading": bool(state["downloading"]),
        "bytes_downloaded": size,
        "total_bytes": total,
        "speed_bps": speed,
        "eta_seconds": int(max(0, total - size) / speed) if speed > 0 else 0,
        "running": running(timeout=0.5),
        "profile_id": saved.id if saved else "",
        "error": str(state["error"]),
    }
