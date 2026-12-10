"""Who is making this request, in multi-user mode.

Every HTTP and WebSocket route needs a login unless its path is listed as public, so a route
added later is closed by default. With multi-user mode off, requests pass through untouched.
"""

from __future__ import annotations

import asyncio
import os
from collections import defaultdict
from collections.abc import Callable
from contextvars import ContextVar
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocket

from shared import accounts
from shared.accounts import Login
from shared.users import bind_user, multi_user_enabled

COOKIE_NAME = "aurigasql_login"
# The user a browser tab was opened as. Tabs share one cookie, so after someone signs in as another
# person in one tab, the others must not go on saving the first person's work into that account.
EXPECTED_USER_HEADER = "x-aurigasql-user"
SIGNED_OUT = "Sign in to continue."
PUBLIC_ROUTES = frozenset({("GET", "/health"), ("GET", "/auth/me"), ("POST", "/auth/login")})

_login: ContextVar[Login | None] = ContextVar("aurigasql_login", default=None)
_sockets: dict[str, set[WebSocket]] = defaultdict(set)


def current_login() -> Login:
    login = _login.get()
    if login is None:
        raise HTTPException(401, SIGNED_OUT)
    return login


def require_admin() -> None:
    """Refuse anyone but the admin; with multi-user mode off, the only user is the admin."""
    if multi_user_enabled() and not current_login().admin:
        raise HTTPException(403, "Only the admin can do this.")


def is_admin() -> bool:
    return not multi_user_enabled() or current_login().admin


def login_token(conn: HTTPConnection) -> str | None:
    return conn.cookies.get(COOKIE_NAME)


def same_site_origin(headers: Headers) -> bool:
    """True unless the request comes from a web page on another address."""
    origin = headers.get("origin")
    if origin is None:
        return True
    public_url = os.getenv("AURIGASQL_PUBLIC_URL", "").strip()
    allowed = {headers.get("host", "").lower()}
    if public_url:
        allowed.add(urlsplit(public_url).netloc.lower())
    return urlsplit(origin).netloc.lower() in allowed - {""}


def still_signed_in() -> bool:
    """For long-lived streams: whether the login that opened them still holds."""
    login = _login.get()
    return login is None or accounts.store().resolve_hash(login.token_hash) is not None


def track_socket(websocket: WebSocket) -> None:
    login = _login.get()
    if login is not None:
        _sockets[login.token_hash].add(websocket)


def untrack_socket(websocket: WebSocket) -> None:
    login = _login.get()
    if login is not None:
        _sockets[login.token_hash].discard(websocket)
        if not _sockets[login.token_hash]:
            del _sockets[login.token_hash]


async def close_sockets(token_hash: str) -> None:
    await asyncio.gather(
        *(ws.close(code=1008) for ws in list(_sockets.get(token_hash, ()))), return_exceptions=True
    )


class LoginMiddleware:
    def __init__(self, app: ASGIApp, is_public_file: Callable[[str], bool] | None = None) -> None:
        self.app = app
        self.is_public_file = is_public_file

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"} or not multi_user_enabled():
            await self.app(scope, receive, send)
            return
        conn = HTTPConnection(scope)
        if not same_site_origin(conn.headers):
            await self._refuse(scope, receive, send, 403, "This page can't use AurigaSQL.")
            return
        login = await asyncio.to_thread(accounts.store().resolve, login_token(conn))
        expected = conn.headers.get(EXPECTED_USER_HEADER) or (conn.query_params.get("user") if scope["type"] == "websocket" else None)
        if login is not None and expected and expected != login.user.id:
            login = None
        if login is None and not self._is_public(scope):
            await self._refuse(scope, receive, send, 401, SIGNED_OUT)
            return
        token = _login.set(login)
        try:
            with bind_user(login.user if login else None):
                await self.app(scope, receive, send)
        finally:
            _login.reset(token)

    def _is_public(self, scope: Scope) -> bool:
        if scope["type"] != "http":
            return False
        method, path = scope["method"], scope["path"]
        if (method, path) in PUBLIC_ROUTES:
            return True
        return method in {"GET", "HEAD"} and self.is_public_file is not None and self.is_public_file(path)

    @staticmethod
    async def _refuse(scope: Scope, receive: Receive, send: Send, status: int, detail: str) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)
