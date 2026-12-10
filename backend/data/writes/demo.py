"""Bookkeeping that connects a demo source's writable copy to its write log."""
from __future__ import annotations


from data import demo_copies
from data.models import DataSource
from data.scope import source_key
from data.sources_test_write import is_writable
from data.writes.registry import service_for
from data.writes.service import source_lock


def open_demo_copy(source: DataSource) -> demo_copies.CopyState:
    """Make sure the copy exists. Writes made to a vanished copy are marked reset; a clean copy follows an updated original."""
    # Under the source lock so a concurrent apply cannot land between the checks and the overwrite.
    # The lock is not reentrant: WriteService never calls this, and callers must not hold it.
    with source_lock(source_key(source)):
        state = demo_copies.ensure_copy(source)
        log = service_for(source).log
        if state.recreated or (state.created and log.active_count() > 0):
            log.mark_reset()
        if state.original_changed and log.active_count() == 0:
            demo_copies.overwrite_copy(source)
            state = demo_copies.CopyState(state.path, state.created, state.recreated, original_changed=False)
        return state


def demo_write_state(source: DataSource) -> dict | None:
    """Write state for the data list; never creates a copy."""
    if demo_copies.is_demo_writable(source):
        # Only a copy with changes needs the hint; a clean copy refreshes silently on next open.
        changes = service_for(source).log.active_count()
        updated = changes > 0 and demo_copies.original_changed(source)
    elif source.source_type == "test_write" and is_writable(source):
        updated = False
    else:
        return None
    return {"writable": True, "changes": service_for(source).log.active_count(), "demo_updated": updated}


def reset_demo_source(source: DataSource) -> list[str]:
    """Restore the original data; returns the ids of the writes that were reset."""
    service = service_for(source)
    with source_lock(source_key(source)):
        demo_copies.overwrite_copy(source)
        return service.log.mark_reset()
