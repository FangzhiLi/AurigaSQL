"""Runs blocking work off the event loop, so that one person can't use up the server's threads.

A model that never answers holds its thread until the call times out. On a shared server each
person's work runs in a small pool of their own, and everyone else, the login check included,
keeps theirs.
"""

from __future__ import annotations

import asyncio
import contextvars
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import ParamSpec, TypeVar

from shared.users import bound_user

P = ParamSpec("P")
T = TypeVar("T")

THREADS_PER_PERSON = 16

_pools: dict[str, ThreadPoolExecutor] = {}
_pools_lock = threading.Lock()


def _pool(user_id: str) -> ThreadPoolExecutor:
    with _pools_lock:
        if user_id not in _pools:
            _pools[user_id] = ThreadPoolExecutor(THREADS_PER_PERSON, thread_name_prefix="person")
        return _pools[user_id]


async def in_thread(func: Callable[P, T], /, *args: P.args, **kwargs: P.kwargs) -> T:
    """asyncio.to_thread, in the signed-in person's own pool when there is one."""
    user = bound_user()
    if user is None:
        return await asyncio.to_thread(func, *args, **kwargs)
    call = partial(contextvars.copy_context().run, func, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(_pool(user.id), call)
