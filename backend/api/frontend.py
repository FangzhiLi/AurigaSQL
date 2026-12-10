"""Serves the built frontend in multi-user mode, so the page and the API share one address."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from shared import config

logger = logging.getLogger(__name__)

# The frontend calls the address it was loaded from when it finds this tag (frontend/src/api/client.ts).
SERVER_TAG = '<meta name="aurigasql-server" content="true">'


def frontend_dir() -> Path:
    configured = os.getenv("AURIGASQL_FRONTEND_DIR", "").strip()
    return Path(configured).expanduser().resolve() if configured else config.REPO_ROOT / "frontend" / "dist"


def frontend_files() -> frozenset[str]:
    """The URL paths of the built frontend; they hold no data, so they need no login."""
    root = frontend_dir()
    if not (root / "index.html").is_file():
        logger.warning("No built frontend at %s. Run `npm run build` in frontend/ and restart.", root)
        return frozenset()
    return frozenset({"/"} | {f"/{path.relative_to(root).as_posix()}" for path in root.rglob("*") if path.is_file()})


def mount_frontend(app: FastAPI) -> None:
    root = frontend_dir()

    async def index() -> HTMLResponse:
        html = (root / "index.html").read_text(encoding="utf-8").replace("<head>", f"<head>\n    {SERVER_TAG}", 1)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    for path in ("/", "/index.html"):
        app.add_api_route(path, index, methods=["GET"], include_in_schema=False)
    app.mount("/", StaticFiles(directory=root))
