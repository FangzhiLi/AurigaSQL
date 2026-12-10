from __future__ import annotations

from dataclasses import replace
from functools import lru_cache

from . import bundled_demo
from .models import DataSource
from .sources_test_write import is_writable, list_test_write_sources  # noqa: F401
from data.connections.demo import list_connected_demo_groups
from data.connections.user import list_connection_sources, resolve_connection_source
from shared.users import User, require_user


@lru_cache(maxsize=1)
def _cached_demo_sources() -> tuple[DataSource, ...]:
    sources: list[DataSource] = []
    sources.extend(bundled_demo.list_sources())
    return tuple(sources)


def _demo_sources(user: User | None) -> list[DataSource]:
    """The bundled demo databases, marked as this user's so changes go to their own copies."""
    user = require_user(user)
    if user is None:
        return list(_cached_demo_sources())
    return [replace(source, owner_root=user.root) for source in _cached_demo_sources()]


def _test_write_sources(user: User | None) -> list[DataSource]:
    # These are one database that everyone would write to, so a shared server doesn't offer them.
    return [] if require_user(user) is not None else list_test_write_sources()


def list_data_sources(user: User | None = None, *, include_not_ready: bool = True) -> list[DataSource]:
    connected_demo_groups = list_connected_demo_groups(user)
    sources = [
        source
        for source in _demo_sources(user)
        if source.source_group in connected_demo_groups
    ]
    sources.extend(list_connection_sources(user))
    sources.extend(_test_write_sources(user))
    if include_not_ready:
        return sources
    return [source for source in sources if source.ready]


def list_demo_data_sources(user: User | None = None, *, include_not_ready: bool = True) -> list[DataSource]:
    sources = _demo_sources(user)
    if include_not_ready:
        return sources
    return [source for source in sources if source.ready]


def resolve_data_source(source_id: str, user: User | None = None) -> DataSource:
    if source_id.startswith("connection:"):
        return resolve_connection_source(source_id, user)
    if source_id.startswith("test-write:"):
        for source in _test_write_sources(user):
            if source.id == source_id:
                return source
        raise KeyError(source_id)
    for source in _demo_sources(user):
        if source.id == source_id:
            return source
    raise KeyError(source_id)


def refresh_data_sources() -> None:
    _cached_demo_sources.cache_clear()
