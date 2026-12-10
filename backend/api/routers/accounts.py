import asyncio

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from api import auth
from shared import accounts
from shared.accounts import LOGIN_IDLE_SECONDS
from shared.users import User, multi_user_enabled

router = APIRouter(prefix="/auth", tags=["accounts"])


class LoginRequest(BaseModel):
    name: str = Field(max_length=400)
    existing_ok: bool = False


class RenameRequest(BaseModel):
    name: str = Field(max_length=400)


class AdminRequest(BaseModel):
    code: str = Field(max_length=400)


def _need_multi_user() -> None:
    if not multi_user_enabled():
        raise HTTPException(409, "This AurigaSQL has a single user, so there is no sign-in.")


def _public(user: User) -> dict:
    return {"id": user.id, "name": user.name}


def _set_cookie(request: Request, response: Response, token: str) -> None:
    https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
    response.set_cookie(
        auth.COOKIE_NAME, token, max_age=LOGIN_IDLE_SECONDS, path="/", httponly=True, samesite="strict", secure=https
    )


async def _end_login(request: Request) -> None:
    token = auth.login_token(request)
    login = await asyncio.to_thread(accounts.store().resolve, token)
    if login is not None:
        await asyncio.to_thread(accounts.store().logout, token)
        await auth.close_sockets(login.token_hash)


@router.get("/me")
async def me(request: Request, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    if not multi_user_enabled():
        return {"multi_user": False, "user": None, "admin": True, "admin_available": False}
    token = auth.login_token(request)
    login = await asyncio.to_thread(accounts.store().resolve, token)
    if login is not None and token:
        _set_cookie(request, response, token)  # renews the 90 days
    return {
        "multi_user": True,
        "user": _public(login.user) if login else None,
        "admin": bool(login and login.admin),
        "admin_available": bool(accounts.admin_code()),
    }


@router.post("/login")
async def login(req: LoginRequest, request: Request, response: Response) -> dict:
    _need_multi_user()
    try:
        user, token = await asyncio.to_thread(accounts.store().login, req.name, existing_ok=req.existing_ok)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except accounts.NameTaken as exc:
        return {"status": "exists", "name": exc.name}
    await _end_login(request)  # switching user ends the login this browser had
    _set_cookie(request, response, token)
    return {"status": "ok", "user": _public(user)}


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict:
    _need_multi_user()
    await _end_login(request)
    response.delete_cookie(auth.COOKIE_NAME, path="/", httponly=True, samesite="strict")
    return {"status": "ok"}


@router.patch("/me")
async def rename(req: RenameRequest) -> dict:
    _need_multi_user()
    try:
        user = await asyncio.to_thread(accounts.store().rename, auth.current_login().user.id, req.name)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except accounts.NameTaken:
        raise HTTPException(409, "Someone already uses that name.") from None
    return {"user": _public(user)}


@router.post("/admin")
async def admin(req: AdminRequest) -> dict:
    _need_multi_user()
    try:
        await asyncio.to_thread(accounts.store().try_admin, auth.current_login().token_hash, req.code)
    except accounts.AdminUnavailable:
        raise HTTPException(409, "No admin code is set on this server.") from None
    except accounts.AdminLocked as exc:
        raise HTTPException(429, f"Too many wrong codes. Try again in {exc.seconds} seconds.") from None
    except accounts.WrongCode:
        raise HTTPException(403, "That code isn't right.") from None
    return {"admin": True}
