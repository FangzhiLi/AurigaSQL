"""Entry point of the backend inside the desktop app."""

from __future__ import annotations

import os
import sys
import threading
import urllib.request

import uvicorn

from shared import local_model

# How long open requests get to finish before the process ends anyway.
SHUTDOWN_SECS = 4


def _end(code: int = 0) -> None:
    """Leave at once: a turn waiting for an answer would otherwise keep its thread, and us, alive."""
    local_model.stop()
    os._exit(code)


def _stop_with_app(server: uvicorn.Server) -> None:
    """The app holds the other end of our stdin. It closes when the app quits, and also if the app is killed."""
    try:
        while sys.stdin.buffer.read(1024):
            pass
    except (OSError, ValueError):
        pass
    server.should_exit = True
    threading.Event().wait(SHUTDOWN_SECS + 1)
    _end()


def _reach_this_computer_directly() -> None:
    """A proxy set on the computer is for the internet. Sent through it, requests to the local model or Ollama fail."""
    proxies = urllib.request.getproxies()
    if not any(proxies.get(scheme) for scheme in ("http", "https", "all")):
        return
    exceptions = [name for name in proxies.pop("no", "").split(",") if name.strip()]
    for scheme, address in proxies.items():
        os.environ.setdefault(f"{scheme}_proxy", address)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = ",".join([*exceptions, "127.0.0.1", "localhost"])


def main() -> None:
    _reach_this_computer_directly()
    server = uvicorn.Server(
        uvicorn.Config(
            "api.app:app",
            host="127.0.0.1",
            port=int(os.getenv("AURIGASQL_BFF_PORT", "6013")),
            log_level=os.getenv("AURIGASQL_BFF_LOG_LEVEL", "warning"),
            access_log=False,
            timeout_graceful_shutdown=SHUTDOWN_SECS,
        )
    )
    if os.getenv("AURIGASQL_STOP_WITH_STDIN") == "1":
        threading.Thread(target=_stop_with_app, args=(server,), daemon=True).start()
    try:
        server.run()
    finally:
        _end(0 if server.started else 1)


if __name__ == "__main__":
    main()
