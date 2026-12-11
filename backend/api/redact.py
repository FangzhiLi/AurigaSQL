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
from shared.users import desktop_app, multi_user_enabled


# "/data" must match the folder itself, not the end of "my/data" or the start of "/data-old". Before
# it may also stand a JSON escape, whose last character looks like part of a word.
_STARTS = r"(?:(?<![A-Za-z0-9_.\-])|(?<=\\[nrtbf])|(?<=\\u[0-9a-fA-F]{4}))"
_ENDS = r"(?![A-Za-z0-9_\-]|\.[A-Za-z0-9_])"


def _spellings(names: set[str]) -> str:
    # JSON text spells non-ASCII folder names either way.
    spelled = {json.dumps(name, ensure_ascii=ascii)[1:-1] for name in names for ascii in (True, False)}
    return "|".join(map(re.escape, sorted(spelled, key=len, reverse=True)))


def _pattern() -> str:
    roots = {config.RUNTIME_ROOT, config.DATASETS_ROOT, config.RESOURCE_ROOT, config.REPO_ROOT}
    roots |= {Path(root).resolve() for root in roots}
    folders = _spellings({str(root) for root in roots if len(str(root)) > 1})
    # A temporary chat's working folder, see data/engines/session.py.
    temporary = _spellings({str(Path(tempfile.gettempdir()) / "aurigasql-")})
    return rf"{_STARTS}(?:(?:{folders}){_ENDS}|{temporary})[^\s\"'`<>|;,()\\]*"


def hide_server_paths(text: str) -> str:
    """Cut server paths in JSON text down to their last part. Unchanged without multi-user mode,
    and in the desktop app, where the files are on the person's own computer."""
    if not multi_user_enabled() or desktop_app():
        return text
    return re.sub(_pattern(), lambda match: match.group().rstrip("/").rsplit("/", 1)[-1], text)


class PublicJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        body = super().render(content)
        return hide_server_paths(body.decode("utf-8")).encode("utf-8") if multi_user_enabled() else body
