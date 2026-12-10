"""Keeps the server's file paths out of what a shared server sends to browsers.

Paths turn up in many places (prompts, tool arguments, database errors), so they are removed
where responses and events become text rather than at each source.
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any

from starlette.responses import JSONResponse

from shared import config
from shared.users import multi_user_enabled


def _roots() -> list[str]:
    roots = {config.RUNTIME_ROOT, config.DATASETS_ROOT, config.RESOURCE_ROOT, config.REPO_ROOT}
    roots |= {Path(root).resolve() for root in roots}
    # A temporary chat's working folder, see data/engines/session.py.
    names = {str(root) for root in roots} | {str(Path(tempfile.gettempdir()) / "aurigasql-")}
    # JSON text spells non-ASCII folder names either way.
    spelled = {json.dumps(name, ensure_ascii=ascii)[1:-1] for name in names if len(name) > 1 for ascii in (True, False)}
    return sorted(spelled, key=len, reverse=True)


def hide_server_paths(text: str) -> str:
    """Cut server paths in JSON text down to their last part. Unchanged without multi-user mode."""
    if not multi_user_enabled():
        return text
    pattern = "(?:" + "|".join(map(re.escape, _roots())) + r")[^\s\"'`<>|;,()\\]*"
    return re.sub(pattern, lambda match: match.group().rstrip("/").rsplit("/", 1)[-1], text)


class PublicJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        body = super().render(content)
        return hide_server_paths(body.decode("utf-8")).encode("utf-8") if multi_user_enabled() else body
