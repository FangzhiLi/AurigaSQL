"""A signed-in person's chats and canvas layouts, kept on the server as the browser sent them."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from typing import Literal

from shared.users import User

StateKey = Literal["app"]


def _connect(user: User) -> sqlite3.Connection:
    user.root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(user.root / "workspace.sqlite", timeout=10)
    conn.execute("CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, body TEXT NOT NULL, saved_at REAL NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS layouts (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, body TEXT NOT NULL)")
    return conn


def load_workspace(user: User) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """(chats, layouts by canvas, state), each item the JSON text it was saved as."""
    with closing(_connect(user)) as conn:
        chats = [row[0] for row in conn.execute("SELECT body FROM chats ORDER BY rowid")]
        layouts = dict(conn.execute("SELECT id, body FROM layouts").fetchall())
        return chats, layouts, dict(conn.execute("SELECT key, body FROM state").fetchall())


def save_chat(user: User, chat_id: str, body: str) -> None:
    with closing(_connect(user)) as conn, conn:
        conn.execute(
            "INSERT INTO chats VALUES (?, ?, ?) ON CONFLICT (id) DO UPDATE SET body = excluded.body, saved_at = excluded.saved_at",
            (chat_id, body, time.time()),
        )


def delete_chat(user: User, chat_id: str) -> None:
    with closing(_connect(user)) as conn, conn:
        conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))


def save_layout(user: User, canvas_id: str, body: str) -> None:
    with closing(_connect(user)) as conn, conn:
        conn.execute("INSERT INTO layouts VALUES (?, ?) ON CONFLICT (id) DO UPDATE SET body = excluded.body", (canvas_id, body))


def delete_layout(user: User, canvas_id: str) -> None:
    with closing(_connect(user)) as conn, conn:
        conn.execute("DELETE FROM layouts WHERE id = ?", (canvas_id,))


def save_state(user: User, key: StateKey, body: str) -> None:
    with closing(_connect(user)) as conn, conn:
        conn.execute("INSERT INTO state VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET body = excluded.body", (key, body))
