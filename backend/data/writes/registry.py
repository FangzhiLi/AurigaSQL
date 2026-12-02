"""One WriteService per data source id, shared by the session runtime and the API.

Revert plans live in memory on the service instance, so every caller must go through
``service_for`` to see the same plans.
"""

import threading
from pathlib import Path

from data.models import DataSource
from data.writes.adapters import adapter_for
from data.writes.log import write_log_for
from data.writes.service import WriteService

# Where write logs are kept; None means the default (RUNTIME_ROOT). Tests point it at a temp dir.
LOG_BASE_DIR: Path | None = None

_services: dict[str, tuple[DataSource, Path | None, WriteService]] = {}
_lock = threading.Lock()


def service_for(source: DataSource) -> WriteService:
    """The service for this source; rebuilt only if the source's definition or log dir changed."""
    with _lock:
        hit = _services.get(source.id)
        if hit is not None and hit[0] == source and hit[1] == LOG_BASE_DIR:
            return hit[2]
        service = WriteService(source, adapter_for(source), write_log_for(source.id, LOG_BASE_DIR))
        _services[source.id] = (source, LOG_BASE_DIR, service)
        return service
