"""Exceptions shared by the write adapters and the write service."""


class WriteConflict(Exception):
    """The data changed under the write, so nothing was written and the user must ask again.

    Raised when the applied effect differs from the previewed one, when rows a revert restores were
    changed outside AurigaSQL, and (through EngineConflict) when the engine aborts the transaction
    because a concurrent transaction changed the same rows. str(e) is the user-facing message.
    """


class EngineConflict(WriteConflict):
    """The engine aborted the transaction because a concurrent transaction changed the same rows.

    Adapters raise it from the engine's own exception (kept as __cause__); the service replaces it
    with a WriteConflict whose message says what was not done and what to ask for again.
    """
