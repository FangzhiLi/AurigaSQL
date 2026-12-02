"""Bookkeeping that connects a demo source's writable copy to its write log."""
from __future__ import annotations


from data import demo_copies
from data.models import DataSource
from data.sources_test_write import is_writable
from data.writes.registry import service_for
from data.writes.service import source_lock


def open_demo_copy(source: DataSource) -> demo_copies.CopyState:
    """Make sure the copy exists. Writes made to a vanished copy are marked reset; a clean copy follows an updated original."""
    # Under the source lock so a concurrent apply cannot land between the checks and the overwrite.
    # The lock is not reentrant: WriteService never calls this, and callers must not hold it.
    with source_lock(source.id):
        state = demo_copies.ensure_copy(source)
        log = service_for(source).log
        if state.recreated:
            log.mark_reset()
        if state.original_changed and log.active_count() == 0:
            demo_copies.overwrite_copy(source)
            state = demo_copies.CopyState(state.path, state.created, state.recreated, original_changed=False)
        return state


def _demo_updated(source: DataSource) -> bool:
    if not demo_copies.copy_path(source).exists():
        return False
    recorded = demo_copies._read_fingerprint(source)
    return recorded is not None and demo_copies._original_changed(source, recorded)


def demo_write_state(source: DataSource) -> dict | None:
    """Write state for the data list; never creates a copy."""
    if demo_copies.is_demo_writable(source):
        updated = _demo_updated(source)
    elif source.source_type == "test_write" and is_writable(source):
        updated = False
    else:
        return None
    return {"writable": True, "changes": service_for(source).log.active_count(), "demo_updated": updated}


def reset_demo_source(source: DataSource) -> list[str]:
    """Restore the original data; returns the ids of the writes that were reset."""
    service = service_for(source)
    with source_lock(source.id):
        demo_copies.overwrite_copy(source)
        return service.log.mark_reset()
