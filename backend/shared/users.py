"""Who is using the app, and where their data lives.

Off by default: with multi-user mode off there is no user, and every path is the app's own
data folder. In multi-user mode each person gets a folder of their own, and code that needs
a user and has none fails instead of falling back to the shared folder.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from shared import config


@dataclass(frozen=True)
class User:
    id: str
    name: str
    root: Path


class MissingUserError(RuntimeError):
    """Multi-user mode reached per-user data without knowing whose it is."""


def multi_user_enabled() -> bool:
    return os.getenv("AURIGASQL_MULTI_USER", "").strip().lower() == "true"


def desktop_app() -> bool:
    """The installed app: everyone who signs in uses this same computer, and there is no admin."""
    return os.getenv("AURIGASQL_DESKTOP", "").strip() == "1"


def users_root() -> Path:
    return config.RUNTIME_ROOT / "users"


# Set by the login middleware and read by the request handlers, which pass the user on explicitly.
_current: ContextVar[User | None] = ContextVar("aurigasql_user", default=None)


@contextmanager
def bind_user(user: User | None) -> Iterator[None]:
    token = _current.set(user)
    try:
        yield
    finally:
        _current.reset(token)


def bound_user() -> User | None:
    """The user this code runs for, or None, also in multi-user mode (work done at startup)."""
    return _current.get() if multi_user_enabled() else None


def require_user(user: User | None) -> User | None:
    """The user to work for; None only when multi-user mode is off."""
    if not multi_user_enabled():
        return None
    if user is None:
        raise MissingUserError("No user for this operation")
    return user


def current_user() -> User | None:
    return require_user(_current.get())
