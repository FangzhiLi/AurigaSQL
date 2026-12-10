"""Name-only accounts and their logins, for multi-user mode.

A login is a random token kept in the browser's cookie; only its hash is stored here.
Admin rights belong to one login, not to a name, because anyone can type a name.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import threading
import time
import unicodedata
import uuid
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from shared.users import User, users_root

NAME_MAX_CHARS = 40
LOGIN_IDLE_SECONDS = 90 * 24 * 60 * 60
_TOUCH_SECONDS = 60 * 60
ADMIN_MAX_TRIES = 5
ADMIN_LOCK_SECONDS = 60


class NameTaken(Exception):
    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name


class AdminUnavailable(Exception):
    """No admin code is set on the server."""


class WrongCode(Exception):
    pass


class AdminLocked(Exception):
    def __init__(self, seconds: int) -> None:
        super().__init__(seconds)
        self.seconds = seconds


@dataclass(frozen=True)
class Login:
    token_hash: str
    user: User
    admin: bool


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def clean_name(name: str) -> str:
    cleaned = " ".join(unicodedata.normalize("NFC", name).split())
    if not cleaned or not any(ch.isprintable() and not ch.isspace() for ch in cleaned):
        raise ValueError("Enter your name.")
    if any(unicodedata.category(ch) in {"Cc", "Cf", "Cs"} for ch in cleaned):
        raise ValueError("That name has characters that can't be used.")
    if len(cleaned) > NAME_MAX_CHARS:
        raise ValueError(f"Use {NAME_MAX_CHARS} characters or fewer.")
    return cleaned


def _name_key(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold()


def admin_code() -> str:
    return os.getenv("AURIGASQL_ADMIN_CODE", "").strip()


def _admin_proof(token_hash: str) -> str:
    """Kept with a login that gave the code, so changing or removing the code ends its rights."""
    code = admin_code()
    return _hash(f"{token_hash}:{code}") if code else ""


class AccountStore:
    def __init__(self, root: Path) -> None:
        self._root = root
        self._db = root / "accounts.sqlite"
        self._lock = threading.Lock()
        self._admin_failures = 0
        self._admin_locked_until = 0.0
        root.mkdir(parents=True, exist_ok=True)
        root.chmod(0o700)
        with self._connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE, created_at REAL NOT NULL)")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS logins (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), "
                "last_used REAL NOT NULL, admin TEXT NOT NULL DEFAULT '')"
            )

    def _connect(self) -> "_Connection":
        return _Connection(self._db)

    def _user(self, user_id: str, name: str) -> User:
        return User(id=user_id, name=name, root=self._root / user_id)

    def login(self, name: str, *, existing_ok: bool) -> tuple[User, str]:
        """Sign in as this name; a name already in use needs existing_ok."""
        cleaned = clean_name(name)
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT id, name FROM users WHERE name_key = ?", (_name_key(cleaned),)).fetchone()
            if row is not None and not existing_ok:
                raise NameTaken(row[1])
            if row is None:
                row = (uuid.uuid4().hex, cleaned)
                conn.execute("INSERT INTO users VALUES (?, ?, ?, ?)", (row[0], row[1], _name_key(cleaned), now))
            user = self._user(*row)
            user.root.mkdir(mode=0o700, exist_ok=True)
            conn.execute("DELETE FROM logins WHERE last_used < ?", (now - LOGIN_IDLE_SECONDS,))
            conn.execute("INSERT INTO logins VALUES (?, ?, ?, '')", (_hash(token), user.id, now))
        return user, token

    def resolve(self, token: str | None) -> Login | None:
        return self.resolve_hash(_hash(token)) if token else None

    def resolve_hash(self, token_hash: str) -> Login | None:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT u.id, u.name, l.admin, l.last_used FROM logins l JOIN users u ON u.id = l.user_id WHERE l.token_hash = ?",
                (token_hash,),
            ).fetchone()
            if row is None or row[3] < now - LOGIN_IDLE_SECONDS:
                return None
            if now - row[3] > _TOUCH_SECONDS:
                conn.execute("UPDATE logins SET last_used = ? WHERE token_hash = ?", (now, token_hash))
        return Login(token_hash, self._user(row[0], row[1]), _admin_proof(token_hash) == row[2] != "")

    def logout(self, token: str | None) -> None:
        if token:
            with self._connect() as conn:
                conn.execute("DELETE FROM logins WHERE token_hash = ?", (_hash(token),))

    def rename(self, user_id: str, name: str) -> User:
        cleaned = clean_name(name)
        with self._lock, self._connect() as conn:
            other = conn.execute("SELECT id, name FROM users WHERE name_key = ?", (_name_key(cleaned),)).fetchone()
            if other is not None and other[0] != user_id:
                raise NameTaken(other[1])
            conn.execute("UPDATE users SET name = ?, name_key = ? WHERE id = ?", (cleaned, _name_key(cleaned), user_id))
        return self._user(user_id, cleaned)

    def try_admin(self, token_hash: str, code: str) -> None:
        """Give this login admin rights. Wrong tries count for the whole server: logins are free to make."""
        expected = admin_code()
        if not expected:
            raise AdminUnavailable
        with self._lock:
            now = time.monotonic()
            if now < self._admin_locked_until:
                raise AdminLocked(int(self._admin_locked_until - now) + 1)
            if not hmac.compare_digest(code.strip().encode("utf-8"), expected.encode("utf-8")):
                self._admin_failures += 1
                if self._admin_failures >= ADMIN_MAX_TRIES:
                    self._admin_failures = 0
                    self._admin_locked_until = now + ADMIN_LOCK_SECONDS
                raise WrongCode
            self._admin_failures = 0
            with self._connect() as conn:
                conn.execute("UPDATE logins SET admin = ? WHERE token_hash = ?", (_admin_proof(token_hash), token_hash))


class _Connection:
    """One short transaction: committed on success, rolled back on error, always closed."""

    def __init__(self, path: Path) -> None:
        self._conn = sqlite3.connect(path, timeout=10)

    def __enter__(self) -> sqlite3.Connection:
        return self._conn

    def __exit__(self, exc_type: object, *_: object) -> None:
        with closing(self._conn):
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()


_stores: dict[Path, AccountStore] = {}
_stores_lock = threading.Lock()


def store() -> AccountStore:
    root = users_root()
    with _stores_lock:
        if root not in _stores:
            _stores[root] = AccountStore(root)
        return _stores[root]
