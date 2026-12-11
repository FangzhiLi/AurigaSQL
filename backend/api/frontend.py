"""Serves the built frontend in multi-user mode, so the page and the API share one address."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from shared import config
from shared.users import desktop_app

logger = logging.getLogger(__name__)

# The frontend calls the address it was loaded from when it finds this tag (frontend/src/api/client.ts).
# "desktop" means that server is the installed app on the person's own computer.
def server_tag() -> str:
    return f'<meta name="aurigasql-server" content="{"desktop" if desktop_app() else "true"}">'


def frontend_dir() -> Path:
    configured = os.getenv("AURIGASQL_FRONTEND_DIR", "").strip()
    return (Path(configured).expanduser() if configured else config.REPO_ROOT / "frontend" / "dist").resolve()


def has_frontend() -> bool:
    root = frontend_dir()
    if (root / "index.html").is_file():
        return True
    logger.warning("No built frontend at %s. Run `npm run build` in frontend/ and restart.", root)
    return False


def is_frontend_file(url_path: str) -> bool:
    """Whether this URL is part of the built frontend; it holds no data, so it needs no login.
    Looked up each time, because a new build changes the file names."""
    if url_path == "/":
        return True
    root = frontend_dir()
    try:
        path = (root / url_path.lstrip("/")).resolve()
        return path.is_relative_to(root) and path.is_file()
    except (OSError, ValueError):
        return False


def mount_frontend(app: FastAPI) -> None:
    root = frontend_dir()

    async def index() -> HTMLResponse:
        html = (root / "index.html").read_text(encoding="utf-8").replace("<head>", f"<head>\n    {server_tag()}", 1)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    for path in ("/", "/index.html"):
        app.add_api_route(path, index, methods=["GET"], include_in_schema=False)
    app.mount("/", StaticFiles(directory=root))
