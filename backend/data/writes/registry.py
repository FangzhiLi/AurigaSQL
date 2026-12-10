"""One WriteService per data source and owner, shared by the session runtime and the API.

Revert plans live in memory on the service instance, so every caller must go through
``service_for`` to see the same plans.
"""

import threading
from pathlib import Path

from data.models import DataSource
from data.scope import source_dir, source_key
from data.writes.adapters import adapter_for
from data.writes.log import write_log_for
from data.writes.service import WriteService
from shared import config

# Where write logs are kept; None means the default (RUNTIME_ROOT). Tests point it at a temp dir.
LOG_BASE_DIR: Path | None = None

_services: dict[str, tuple[DataSource, Path, WriteService]] = {}
_lock = threading.Lock()


def service_for(source: DataSource) -> WriteService:
    """The service for this source; rebuilt only if the source's definition or log dir changed."""
    key = source_key(source)
    base_dir = source_dir(source, "", LOG_BASE_DIR or config.RUNTIME_ROOT)
    with _lock:
        hit = _services.get(key)
        if hit is not None and hit[0] == source and hit[1] == base_dir:
            return hit[2]
        service = WriteService(source, adapter_for(source), write_log_for(source.id, base_dir))
        _services[key] = (source, base_dir, service)
        return service
