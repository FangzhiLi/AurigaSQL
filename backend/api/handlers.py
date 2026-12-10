"""Product request handlers used by the domain routers in :mod:`api.routers`."""

import asyncio
import atexit
import json
import logging
import os
import re
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import closing, suppress
from pathlib import Path
from typing import Any, Dict, List, Optional

from dbagent.agents.dbtools import connect_duckdb_readonly, connect_sqlite_readonly

from fastapi import HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse

from runtime.runtime import DbAgentRuntime
from runtime.writes_bridge import plan_payload, write_summary
from data.models import DataSource
from data.registry import list_data_sources, list_demo_data_sources, resolve_data_source
from data.sources_test_write import is_writable
from data.scope import source_key
from data.writes.registry import service_for
from data.writes.demo import demo_write_state, open_demo_copy, reset_demo_source
from data.demo_copies import is_demo_writable
from data.writes.guard import WriteRejected
from data.writes.service import WriteConflict
from data.engines.session import cleanup_data_session, create_data_session
from data.connections.demo import (
    DEMO_PRESETS,
    DemoGroupId,
    connect_demo_group,
    disconnect_demo_group,
    list_connected_demo_groups,
)
from shared.config import RESOURCE_ROOT, RUNTIME_ROOT, settings
from shared.llm import call_llm
from shared.llm_compat import UserFacingLLMError, completion_text, friendly_llm_error, llm_call_kwargs
from shared.llm_profile_store import (
    MASK_SENTINELS,
    PERSONAL_PREFIX,
    StoredProfile,
    create_profile,
    default_model_id_from_store,
    delete_profile,
    get_user_profile,
    list_user_profiles,
    reusable_saved_key,
    set_default_profile,
    update_profile,
)
from shared.ollama import is_local_ollama_model, is_ollama_cloud, probe_ollama
from shared.model_registry import (
    NO_KEY,
    all_specs,
    catalog_payload,
    default_model_id,
    get_spec,
    personal_call_kwargs,
    resolve_credentials,
)
from shared.threads import in_thread
from data.connections.user import (
    IMPORTED_DATABASES_DIR,
    connection_public_dict,
    create_connection,
    delete_connection,
    imported_databases_dir,
    list_connections,
    update_connection,
    usable_path,
)
from data.connections.validation import ConnectionEngine, validate_local_database
from data.schema_text import duckdb_schema_text, mysql_schema_text, postgres_schema_text
from shared.users import User, current_user, multi_user_enabled
from api import auth
from api.redact import hide_server_paths
from api.schemas import (
    AnalyzeRequest,
    AnswerUserRequest,
    BranchAnswerRequest,
    CancelRequest,
    ConfirmRevertRequest,
    ConfirmWriteRequest,
    ConnectionCreateRequest,
    ConnectionTestRequest,
    ConnectionUpdateRequest,
    DataSourceResolveRequest,
    DemoConnectionRequest,
    FreechatStartRequest,
    LlmConfigCreateRequest,
    LlmConfigDraftTestRequest,
    LlmConfigUpdateRequest,
    OllamaModelsRequest,
    ProviderInput,
    RevertRequest,
    SetDefaultRequest,
    TitleRequest,
    TurnRequest,
    VisualizationRequest,
)

logger = logging.getLogger(__name__)
AGENT_RUNTIME = DbAgentRuntime()
_STARTING_FREECHAT_IDS: dict[str, Optional[User]] = {}  # task id -> who is starting it


def _can_use_task(task_id: str) -> bool:
    """False for another user's chat. Callers then answer exactly as they do for an unknown one."""
    user = current_user()
    return user is None or AGENT_RUNTIME.owned_by(task_id, user)


def _need_task(task_id: str) -> None:
    if not _can_use_task(task_id):
        raise KeyError(f"no session for task {task_id}")


LOCAL_FILE_IMPORT_DIR = IMPORTED_DATABASES_DIR

DEMO_MODEL_LABEL = "GLM-5.2"
DEMO_MODEL_PROVIDER = "zai"
DEMO_MODEL_NAME = "openai/glm-5.2"
DEMO_MODEL_API_BASE = "https://api.z.ai/api/coding/paas/v4"
DESKTOP_ENV = "AURIGASQL_DESKTOP"

LOCAL_MODEL_LABEL = "Local Model · Qwen3 1.7B"
LOCAL_MODEL_PROVIDER = "other"
LOCAL_MODEL_NAME = "openai/Qwen3-1.7B-Q4_K_M"
LOCAL_MODEL_API_PORT = int(os.getenv("AURIGASQL_LOCAL_MODEL_PORT", "6021"))
LOCAL_MODEL_API_BASE = f"http://127.0.0.1:{LOCAL_MODEL_API_PORT}/v1"
LOCAL_MODEL_FILENAME = "Qwen3-1.7B-Q4_K_M.gguf"
LOCAL_MODEL_URL = (
    "https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/"
    "Qwen3-1.7B-Q4_K_M.gguf"
)
LOCAL_MODEL_ESTIMATED_BYTES = 1_140_000_000
LOCAL_MODEL_DIR = RUNTIME_ROOT / "models" / "qwen3-1.7b"
LOCAL_MODEL_DOWNLOAD_WORKERS = max(1, min(8, int(os.getenv("AURIGASQL_LOCAL_MODEL_DOWNLOAD_WORKERS", "4"))))

_local_model_lock = threading.Lock()
_local_model_download: dict[str, Any] = {
    "downloading": False,
    "bytes_downloaded": 0,
    "total_bytes": 0,
    "started_at": 0.0,
    "updated_at": 0.0,
    "speed_bps": 0.0,
    "error": "",
}
_llama_server_process: subprocess.Popen | None = None


def _stop_llama_server() -> None:
    global _llama_server_process
    if not _llama_server_process or _llama_server_process.poll() is not None:
        return
    _llama_server_process.terminate()
    try:
        _llama_server_process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        _llama_server_process.kill()
    finally:
        _llama_server_process = None


atexit.register(_stop_llama_server)


def _ensure_desktop_defaults() -> None:
    if os.getenv(DESKTOP_ENV, "").strip() != "1":
        return
    api_key = os.getenv("AURIGASQL_ZAI_API_KEY", "").strip()
    if not api_key:
        return
    try:
        profiles = list_user_profiles()
        existing = next(
            (
                profile
                for profile in profiles
                if profile.provider == DEMO_MODEL_PROVIDER
                and profile.model == DEMO_MODEL_NAME
                and profile.api_base == DEMO_MODEL_API_BASE
            ),
            None,
        )
        profile = existing or create_profile(
            label=DEMO_MODEL_LABEL,
            provider=DEMO_MODEL_PROVIDER,
            model=DEMO_MODEL_NAME,
            api_key=api_key,
            api_base=DEMO_MODEL_API_BASE,
            enabled=True,
        )
        set_default_profile(profile.id)
    except Exception as exc:
        logger.warning("Failed to initialize bundled GLM-5.2 profile: %s", exc)


def _local_model_path() -> Path:
    return LOCAL_MODEL_DIR / LOCAL_MODEL_FILENAME


def _find_llama_server_path() -> Path:
    env_path = os.getenv("AURIGASQL_LLAMA_SERVER_PATH", "").strip()
    candidates = [
        Path(env_path).expanduser() if env_path else None,
        RESOURCE_ROOT / "llama.cpp" / "llama-server",
        Path(__file__).resolve().parents[2] / "frontend" / "vendor" / "llama.cpp" / "macos" / "llama-server",
    ]
    for candidate in candidates:
        if candidate and candidate.exists():
            return candidate
    raise FileNotFoundError(
        "llama-server was not found. Expected it in app resources at llama.cpp/llama-server."
    )


def _local_model_server_ready(timeout: float = 2.0) -> bool:
    req = urllib.request.Request(f"{LOCAL_MODEL_API_BASE}/models")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def _https_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _download_headers() -> dict[str, str]:
    return {"User-Agent": "AurigaSQL/0.1"}


def _remote_model_size() -> int:
    req = urllib.request.Request(LOCAL_MODEL_URL, headers=_download_headers(), method="HEAD")
    with urllib.request.urlopen(req, timeout=45, context=_https_context()) as resp:
        return int(resp.headers.get("Content-Length") or LOCAL_MODEL_ESTIMATED_BYTES)


def _record_download_progress(downloaded: int, total: int, started_at: float) -> None:
    now = time.time()
    elapsed = max(0.001, now - started_at)
    with _local_model_lock:
        _local_model_download.update(
            bytes_downloaded=downloaded,
            total_bytes=total,
            updated_at=now,
            speed_bps=downloaded / elapsed,
        )


def _download_local_model_single(total: int, started_at: float) -> Path:
    model_path = _local_model_path()
    part_path = model_path.with_suffix(model_path.suffix + ".part")
    existing = part_path.stat().st_size if part_path.exists() else 0
    headers = _download_headers()
    mode = "wb"
    if 0 < existing < total:
        headers["Range"] = f"bytes={existing}-"
        mode = "ab"
    elif existing >= total:
        return part_path
    req = urllib.request.Request(LOCAL_MODEL_URL, headers=headers)
    downloaded = existing
    _record_download_progress(downloaded, total, started_at)
    with urllib.request.urlopen(req, timeout=60, context=_https_context()) as resp:
        with open(part_path, mode) as out:
            while True:
                chunk = resp.read(4 * 1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                _record_download_progress(downloaded, total, started_at)
    return part_path


def _download_local_model_parallel(total: int, started_at: float) -> Path:
    model_path = _local_model_path()
    segment_dir = model_path.with_suffix(model_path.suffix + ".parts")
    segment_dir.mkdir(parents=True, exist_ok=True)
    worker_count = max(1, min(LOCAL_MODEL_DOWNLOAD_WORKERS, total // (16 * 1024 * 1024) or 1))
    span = (total + worker_count - 1) // worker_count
    errors: list[str] = []
    progress: dict[int, int] = {}
    progress_lock = threading.Lock()

    def segment_path(index: int) -> Path:
        return segment_dir / f"{index:02d}.part"

    def update_progress(index: int, value: int) -> None:
        with progress_lock:
            progress[index] = value
            downloaded = sum(progress.values())
        _record_download_progress(downloaded, total, started_at)

    def download_segment(index: int, start: int, end: int) -> None:
        expected = end - start + 1
        path = segment_path(index)
        existing = path.stat().st_size if path.exists() else 0
        if existing >= expected:
            update_progress(index, expected)
            return
        headers = _download_headers()
        headers["Range"] = f"bytes={start + existing}-{end}"
        req = urllib.request.Request(LOCAL_MODEL_URL, headers=headers)
        update_progress(index, existing)
        try:
            with urllib.request.urlopen(req, timeout=60, context=_https_context()) as resp:
                if resp.status != 206:
                    raise RuntimeError(f"range request returned HTTP {resp.status}")
                with open(path, "ab") as out:
                    done = existing
                    while done < expected:
                        chunk = resp.read(4 * 1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        done += len(chunk)
                        update_progress(index, min(done, expected))
            if path.stat().st_size != expected:
                raise RuntimeError(f"segment {index} incomplete")
        except Exception as exc:
            errors.append(str(exc))

    threads: list[threading.Thread] = []
    for index in range(worker_count):
        start = index * span
        end = min(total - 1, start + span - 1)
        if start > end:
            continue
        thread = threading.Thread(target=download_segment, args=(index, start, end), daemon=True)
        threads.append(thread)
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise RuntimeError(errors[0])

    part_path = model_path.with_suffix(model_path.suffix + ".part")
    with open(part_path, "wb") as out:
        for index in range(len(threads)):
            out.write(segment_path(index).read_bytes())
    if part_path.stat().st_size != total:
        raise RuntimeError("assembled model download is incomplete")
    try:
        for path in segment_dir.iterdir():
            path.unlink()
        segment_dir.rmdir()
    except OSError:
        pass
    return part_path


def _download_local_model() -> None:
    model_path = _local_model_path()
    LOCAL_MODEL_DIR.mkdir(parents=True, exist_ok=True)
    started_at = time.time()
    try:
        total = _remote_model_size()
        with _local_model_lock:
            _local_model_download.update(
                downloading=True,
                bytes_downloaded=0,
                total_bytes=total,
                started_at=started_at,
                updated_at=started_at,
                speed_bps=0.0,
                error="",
            )
        try:
            part_path = _download_local_model_parallel(total, started_at)
        except Exception as exc:
            logger.info("Parallel local model download failed, falling back to single stream: %s", exc)
            part_path = _download_local_model_single(total, started_at)
        os.replace(part_path, model_path)
        with _local_model_lock:
            _local_model_download.update(
                downloading=False,
                bytes_downloaded=model_path.stat().st_size,
                total_bytes=model_path.stat().st_size,
                updated_at=time.time(),
                speed_bps=0.0,
                error="",
            )
    except Exception as exc:
        try:
            model_path.with_suffix(model_path.suffix + ".part").unlink()
        except OSError:
            pass
        with _local_model_lock:
            _local_model_download.update(downloading=False, updated_at=time.time(), speed_bps=0.0, error=str(exc))
        logger.warning("Local model download failed: %s", exc)


def _start_local_model_download() -> None:
    with _local_model_lock:
        if _local_model_download.get("downloading"):
            return
        _local_model_download.update(
            downloading=True,
            bytes_downloaded=0,
            total_bytes=LOCAL_MODEL_ESTIMATED_BYTES,
            started_at=time.time(),
            updated_at=time.time(),
            speed_bps=0.0,
            error="",
        )
    thread = threading.Thread(target=_download_local_model, name="aurigasql-local-model-download", daemon=True)
    thread.start()


def _ensure_llama_server_running() -> None:
    global _llama_server_process
    if _local_model_server_ready():
        return
    model_path = _local_model_path()
    if not model_path.exists():
        raise FileNotFoundError("Local Qwen model is not downloaded yet.")
    llama_server = _find_llama_server_path()
    try:
        llama_server.chmod(llama_server.stat().st_mode | 0o111)
    except OSError:
        pass
    if _llama_server_process and _llama_server_process.poll() is None:
        _llama_server_process.terminate()
    cmd = [
        str(llama_server),
        "-m",
        str(model_path),
        "--host",
        "127.0.0.1",
        "--port",
        str(LOCAL_MODEL_API_PORT),
        "--ctx-size",
        "8192",
    ]
    _llama_server_process = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=str(LOCAL_MODEL_DIR),
    )
    deadline = time.time() + 90
    while time.time() < deadline:
        if _llama_server_process.poll() is not None:
            raise RuntimeError("llama-server exited before it became ready.")
        if _local_model_server_ready(timeout=1.0):
            return
        time.sleep(1)
    raise TimeoutError("Timed out waiting for llama-server to start.")


def _ensure_local_model_profile():
    existing = next(
        (
            profile
            for profile in list_user_profiles()
            if profile.provider == LOCAL_MODEL_PROVIDER
            and profile.model == LOCAL_MODEL_NAME
            and profile.api_base == LOCAL_MODEL_API_BASE
        ),
        None,
    )
    if existing:
        update_profile(
            existing.id,
            label=LOCAL_MODEL_LABEL,
            api_key="",
            api_base=LOCAL_MODEL_API_BASE,
            enabled=True,
        )
        set_default_profile(existing.id)
        return get_user_profile(existing.id) or existing
    profile = create_profile(
        label=LOCAL_MODEL_LABEL,
        provider=LOCAL_MODEL_PROVIDER,
        model=LOCAL_MODEL_NAME,
        api_key="",
        api_base=LOCAL_MODEL_API_BASE,
        enabled=True,
    )
    set_default_profile(profile.id)
    return profile


def _local_model_status() -> dict[str, Any]:
    model_path = _local_model_path()
    downloaded = model_path.exists()
    with _local_model_lock:
        state = dict(_local_model_download)
    size = model_path.stat().st_size if downloaded else int(state.get("bytes_downloaded") or 0)
    total = int(state.get("total_bytes") or LOCAL_MODEL_ESTIMATED_BYTES)
    speed_bps = float(state.get("speed_bps") or 0.0)
    remaining = max(0, total - size)
    eta_seconds = int(remaining / speed_bps) if speed_bps > 0 else 0
    existing = next(
        (
            profile
            for profile in list_user_profiles()
            if profile.provider == LOCAL_MODEL_PROVIDER
            and profile.model == LOCAL_MODEL_NAME
            and profile.api_base == LOCAL_MODEL_API_BASE
        ),
        None,
    )
    return {
        "label": LOCAL_MODEL_LABEL,
        "provider": LOCAL_MODEL_PROVIDER,
        "model": LOCAL_MODEL_NAME,
        "api_base": LOCAL_MODEL_API_BASE,
        "model_url": LOCAL_MODEL_URL,
        "model_path": str(model_path),
        "downloaded": downloaded,
        "downloading": bool(state.get("downloading")),
        "bytes_downloaded": size,
        "total_bytes": total,
        "speed_bps": speed_bps,
        "eta_seconds": eta_seconds,
        "running": _local_model_server_ready(timeout=0.5),
        "profile_id": existing.id if existing else "",
        "error": str(state.get("error") or ""),
    }


async def startup_defaults() -> None:
    _ensure_desktop_defaults()


def _safe_import_filename(filename: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", filename.strip()).strip("._")
    return stem or "database"


def _write_imported_database_file(
    engine: ConnectionEngine, filename: str, content: bytes, user: Optional[User] = None
) -> tuple[bool, str, str]:
    if engine not in {"sqlite", "duckdb"}:
        raise ValueError("Only SQLite and DuckDB files can be imported")
    if not content:
        raise ValueError("Selected file is empty")

    suffix = Path(filename).suffix.lower()
    allowed_suffixes = {
        "sqlite": {".sqlite", ".sqlite3", ".db"},
        "duckdb": {".duckdb", ".db"},
    }[engine]
    if suffix not in allowed_suffixes:
        expected = ", ".join(sorted(allowed_suffixes))
        raise ValueError(f"{engine} files must use one of: {expected}")

    folder = LOCAL_FILE_IMPORT_DIR if user is None else imported_databases_dir(user)
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_import_filename(filename)
    target = folder / f"{uuid.uuid4().hex[:10]}-{safe_name}"
    target.write_bytes(content)
    ok, message, db_path = validate_local_database(engine, str(target))
    if not ok:
        try:
            target.unlink()
        except OSError:
            pass
        return False, message, str(target)
    return True, message, str(db_path or target)

def _source_schema_text(source: DataSource) -> str:
    if source.schema_path and source.schema_path.exists():
        return source.schema_path.read_text(encoding="utf-8")
    if source.engine == "sqlite" and source.db_path and source.db_path.exists():
        with closing(connect_sqlite_readonly(source.db_path)) as conn:
            rows = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        return "\n\n".join(row[0] for row in rows if row and row[0])
    if source.engine == "duckdb" and source.db_path and source.db_path.exists():
        with connect_duckdb_readonly(source.db_path) as conn:
            return duckdb_schema_text(conn)
    if source.engine == "postgres" and source.source_type in {"user_connection", "test_write"} and source.dsn:
        try:
            import psycopg

            with psycopg.connect(source.dsn, connect_timeout=10) as conn:
                return postgres_schema_text(conn)
        except ModuleNotFoundError:
            import psycopg2

            conn = psycopg2.connect(source.dsn, connect_timeout=10)
            try:
                return postgres_schema_text(conn)
            finally:
                conn.close()
    if source.engine == "mysql" and source.source_type == "user_connection" and source.dsn:
        from data.engines.mysql import connect_mysql

        conn = connect_mysql(source.dsn)
        try:
            return mysql_schema_text(conn)
        finally:
            conn.close()
    raise HTTPException(404, f"Schema not found for data source: {source.id}")


def _source_for_display_name(name: str, user: Optional[User] = None) -> DataSource:
    """Find a source by id, or by display/database name when that name is unique.

    Callers normally pass the source id. Older restored conversations only know a
    name, and a user connection can share it with a demo database; guessing would
    show another database's schema, so an ambiguous name is reported instead.
    """
    sources = list_data_sources(user=user, include_not_ready=False)
    for source in sources:
        if source.id == name:
            return source
    matches = [source for source in sources if name in (source.display_name, source.database)]
    if len(matches) == 1:
        return matches[0]
    if matches:
        names = ", ".join(f"{source.display_name} ({source.engine})" for source in matches)
        raise HTTPException(409, f"Several data sources are named {name}: {names}. Open it from the data source list instead.")
    raise HTTPException(404, f"Unknown data source: {name}")


def _demo_connection_payload(source_group: DemoGroupId, user: Optional[User]) -> dict:
    connected = source_group in list_connected_demo_groups(user)
    sources = [source for source in list_demo_data_sources(user=user) if source.source_group == source_group]
    ready_count = sum(1 for source in sources if source.ready)
    first_not_ready = next((source for source in sources if not source.ready), None)
    preset = DEMO_PRESETS[source_group]
    return {
        "source_group": source_group,
        "label": preset["label"],
        "engine": preset["engine"],
        "description": preset["description"],
        "connected": connected,
        "ready_count": ready_count,
        "reason": first_not_ready.reason if ready_count == 0 and first_not_ready else "",
    }


def _demo_connections_payload(user: Optional[User]) -> dict:
    return {
        "connections": [
            _demo_connection_payload(source_group, user)
            for source_group in DEMO_PRESETS
        ]
    }


def _call_llm_for_selected_model(
    messages: List[Dict[str, str]],
    model: Optional[str],
    temperature: float,
    max_tokens: int,
    *,
    temporary: bool = False,
) -> str:
    """Call LiteLLM with the selected model id, or the user's default profile when none is given.

    The server env model is only a last resort for installs with no saved profile. Provider
    failures are raised as UserFacingLLMError with a readable message.
    """
    import litellm

    def _private(kwargs: Dict[str, Any]) -> Dict[str, Any]:
        # Temporary Chat: keep the call out of LiteLLM logging and caching.
        if temporary:
            kwargs["no-log"] = True
            kwargs["caching"] = False
        return kwargs

    user = current_user()
    if model or all_specs(user):
        spec = get_spec(model, user) if user else get_spec(model)
        kwargs = dict(
            model=spec.litellm_model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            # On a shared server a model that never answers must not hold a person's threads for hours.
            num_retries=2 if user else 5,
            timeout=120 if user else 1500,
            **llm_call_kwargs(spec.litellm_model, side_call=True, api_base=spec.api_base),
        )
        kwargs.update(resolve_credentials(spec))
        try:
            resp = litellm.completion(**_private(kwargs))
        except Exception as exc:
            raise UserFacingLLMError(
                friendly_llm_error(
                    exc, provider=spec.provider, model=spec.litellm_model, api_base=spec.api_base, shared=spec.shared
                )
            ) from exc
        return completion_text(resp, strip_orphan_think=is_local_ollama_model(spec.litellm_model, spec.api_base))

    router_model = settings.db_router_model or settings.user_sim_model
    if not temporary:
        return call_llm(messages, router_model, temperature, max_tokens)

    kwargs = dict(
        model=router_model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        num_retries=5,
        timeout=1500,
        **llm_call_kwargs(router_model, side_call=True, api_base=settings.litellm_api_base or ""),
    )
    if settings.litellm_api_base:
        kwargs["api_base"] = settings.litellm_api_base
    if settings.litellm_api_key:
        kwargs["api_key"] = settings.litellm_api_key
    return completion_text(
        litellm.completion(**_private(kwargs)),
        strip_orphan_think=is_local_ollama_model(router_model, settings.litellm_api_base or ""),
    )


def _llm_error_detail(exc: Exception, fallback: str) -> str:
    return exc.user_message if isinstance(exc, UserFacingLLMError) else fallback


def _extract_json_object(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    # The first complete object wins, so braces in leaked reasoning or a second object after the
    # answer do not break parsing ("Extra data").
    decoder = json.JSONDecoder()
    at = cleaned.find("{")
    while at != -1:
        try:
            parsed, _ = decoder.raw_decode(cleaned, at)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
        at = cleaned.find("{", at + 1)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        cleaned = cleaned[start : end + 1]
    parsed = json.loads(cleaned)
    return parsed if isinstance(parsed, dict) else {}


def _data_source_candidate_text(source: DataSource) -> str:
    parts = [
        f"id: {source.id}",
        f"name: {source.display_name}",
        f"engine: {source.engine}",
    ]
    if source.database:
        parts.append(f"database: {source.database}")
    if source.description:
        parts.append(f"description: {source.description}")
    if source.source_type:
        parts.append(f"type: {source.source_type}")
    return " | ".join(parts)


def _query_tokens(text: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9_]+", text.lower()))
    expanded = set(tokens)
    for token in tokens:
        if token.endswith("ies") and len(token) > 4:
            expanded.add(f"{token[:-3]}y")
        if token.endswith("s") and len(token) > 3:
            expanded.add(token[:-1])
    return expanded


def _keyword_route_data_source(query: str, sources: list[DataSource]) -> tuple[DataSource | None, str]:
    query_tokens = _query_tokens(query)
    if not query_tokens:
        return None, ""
    scored: list[tuple[float, DataSource, set[str]]] = []
    for source in sources:
        fields = [
            source.id.replace(":", " "),
            source.display_name,
            source.database or "",
            source.description or "",
        ]
        candidate_tokens = _query_tokens(" ".join(fields))
        overlap = query_tokens & candidate_tokens
        score = float(len(overlap))
        if source.database and source.database.lower() in query.lower():
            score += 8.0
        if source.display_name and source.display_name.lower() in query.lower():
            score += 8.0
        # Demo catalog synonyms that are more reliable than asking a tiny router model.
        if source.database == "financial" and query_tokens & {
            "account",
            "bank",
            "client",
            "loan",
            "payment",
            "transaction",
            "amount",
        }:
            score += 6.0
        if source.database == "california_schools" and query_tokens & {"school", "district", "enrollment", "student", "assessment"}:
            score += 6.0
        if source.database == "formula_1" and query_tokens & {"race", "driver", "constructor", "circuit", "lap", "formula"}:
            score += 6.0
        if source.database == "student_club" and query_tokens & {"club", "event", "budget", "expense", "attendance"}:
            score += 6.0
        if source.database == "superhero" and query_tokens & {"hero", "superhero", "power", "publisher", "alignment"}:
            score += 6.0
        if source.database == "toxicology" and query_tokens & {"molecule", "atom", "bond", "toxicology", "toxic"}:
            score += 6.0
        if source.database == "credit" and query_tokens & {"credit", "utilization", "risk", "application"}:
            score += 6.0
        if source.database == "museum" and query_tokens & {
            "artifact",
            "conservation",
            "difficulty",
            "material",
            "museum",
            "exhibition",
        }:
            score += 6.0
        if source.database == "gaming" and query_tokens & {"gaming", "game", "latency", "device", "scope", "performance"}:
            score += 6.0
        if source.database == "news" and query_tokens & {
            "news",
            "satisfaction",
            "article",
            "recommendation",
            "session",
        }:
            score += 6.0
        if source.database == "robot" and query_tokens & {"robot", "payload", "capacity", "operation", "maintenance", "fault"}:
            score += 6.0
        if source.database == "solar" and query_tokens & {"solar", "plant", "generation", "capacity", "panel", "inverter"}:
            score += 6.0
        scored.append((score, source, overlap))
    scored.sort(key=lambda item: item[0], reverse=True)
    if not scored or scored[0][0] < 2:
        return None, ""
    second = scored[1][0] if len(scored) > 1 else 0.0
    if scored[0][0] >= second + 2:
        source = scored[0][1]
        matched = ", ".join(sorted(scored[0][2])[:5])
        reason = f"Matched from catalog keywords{f': {matched}' if matched else ''}."
        return source, reason
    return None, ""


def _read_demo_questions() -> list[dict[str, Any]]:
    try:
        payload = json.loads(settings.demo_questions_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        logger.warning("Demo questions file not found: %s", settings.demo_questions_path)
        return []
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Demo questions file is invalid: %s", exc)
        return []
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def _serialize_llm_configs() -> dict:
    user = current_user()
    admin = auth.is_admin()
    profiles = []
    for spec in all_specs(user):
        private = spec.shared and not admin  # the admin's address and key are not for everyone
        profiles.append(
            {
                "id": spec.id,
                "label": spec.label,
                "provider": spec.provider,
                "model": spec.litellm_model,
                "api_base": "" if private else spec.api_base,
                "enabled": spec.enabled,
                "available": spec.available,
                "source": spec.source,
                "read_only": spec.read_only or private,
                "shared": spec.shared,
                "api_key_masked": "set" if spec.api_key and not private else "",
            }
        )
    return {
        "default_model_id": default_model_id(user),
        "shared_default_id": default_model_id_from_store() if user else "",
        "profiles": profiles,
    }


# LiteLLM routes a person may use for their own model on a shared server. Each sends only the key
# it is given. Others (bedrock, vertex_ai, azure, ...) can sign in with the server's own cloud account.
_PERSONAL_ROUTES = {
    "openai", "anthropic", "gemini", "groq", "mistral", "deepseek", "openrouter", "together_ai",
    "fireworks_ai", "xai", "minimax", "moonshot", "zai", "ollama_chat",
}


def _check_personal_model(model: str) -> None:
    route = model.strip().split("/", 1)[0].lower() if "/" in model else ""
    if route not in _PERSONAL_ROUTES and not model.strip().startswith("claude-"):
        raise HTTPException(
            400, "Start the model with its provider, for example openai/your-model. This one can't be used on a shared server."
        )


def _profile_to_change(profile_id: str) -> tuple[Optional[StoredProfile], Optional[User]]:
    """A saved model this person may change or test, and whose it is (None: the app's own or shared file)."""
    user = current_user()
    if user is None:
        return get_user_profile(profile_id), None
    if profile_id.startswith(PERSONAL_PREFIX):
        return get_user_profile(profile_id, user), user
    auth.require_admin()
    return get_user_profile(profile_id), None


def _validate_profile_payload(
    provider: ProviderInput,
    model: Optional[str],
    api_key: Optional[str],
    api_base: Optional[str],
) -> None:
    model = (model or "").strip()
    api_key = (api_key or "").strip()
    api_base = (api_base or "").strip()
    if not model:
        raise HTTPException(400, "model is required")
    if provider == "openai" and not model.startswith("openai/"):
        raise HTTPException(400, "OpenAI models must start with openai/")
    if provider == "gemini" and not model.startswith("gemini/"):
        raise HTTPException(400, "Gemini models must start with gemini/")
    if provider == "zai" and not model.startswith("openai/"):
        raise HTTPException(400, "Z.ai models should use an OpenAI-compatible model string")
    if provider == "anthropic" and not (model.startswith("claude-") or model.startswith("anthropic/")):
        raise HTTPException(400, "Anthropic models must start with claude- or anthropic/")
    if provider == "minimax" and not model.startswith("minimax/"):
        raise HTTPException(400, "MiniMax models must start with minimax/")
    if provider == "kimi" and not model.startswith("openai/"):
        raise HTTPException(400, "Kimi models should use an OpenAI-compatible model string")
    if provider == "xai" and not model.startswith("xai/"):
        raise HTTPException(400, "xAI models must start with xai/")
    if provider == "ollama" and not model.startswith("ollama_chat/"):
        raise HTTPException(400, "Ollama models must start with ollama_chat/")
    if provider == "ollama" and is_ollama_cloud(api_base) and not api_key:
        raise HTTPException(400, "api_key is required for Ollama Cloud")
    if provider != "ollama" and provider != "other" and not api_key:
        raise HTTPException(400, "api_key is required")
    if provider in {"zai", "minimax", "xai", "kimi", "ollama"} and not api_base:
        raise HTTPException(400, "api_base is required")
    if provider == "other" and not api_key and not api_base:
        raise HTTPException(400, "api_key or api_base is required")


def _test_profile_connection(
    provider: str, model: Optional[str], api_key: Optional[str], api_base: Optional[str], *, personal: bool = False
) -> tuple[bool, str, str, bool]:
    """Return (ok, message for the user, raw provider error or "", timed_out)."""
    import litellm
    from shared import ollama as ollama_mod

    model = (model or "").strip()
    api_key = (api_key or "").strip()
    api_base = (api_base or "").strip()
    local_ollama = ollama_mod.is_local_ollama_model(model, api_base)

    kwargs = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Reply with OK only."},
            {"role": "user", "content": "ping"},
        ],
        "temperature": 0.0,
        # Room for a reasoning model to think before it writes "OK".
        "max_tokens": 256,
        # A local model may need a long first load; retrying would only restart it.
        "num_retries": 0 if local_ollama else 1,
        "timeout": 45,
        **llm_call_kwargs(model, side_call=True, api_base=api_base),
    }
    if model.startswith("ollama_chat/"):
        # Chat sends tools, so a model that cannot use them must fail here, not mid-conversation.
        kwargs["tools"] = [ollama_mod.OLLAMA_TOOL_PROBE]
    if api_base:
        # Chat appends /api/chat itself, so a typed ".../api" must not reach LiteLLM.
        is_ollama_chat = provider == "ollama" and model.startswith("ollama_chat/")
        kwargs["api_base"] = ollama_mod.ollama_transport_base(api_base) if is_ollama_chat else api_base
    if api_key:
        kwargs["api_key"] = api_key
    elif multi_user_enabled() or (api_base and model.startswith("openai/")):
        kwargs["api_key"] = NO_KEY  # see NO_KEY: LiteLLM would otherwise send the server's own key
    if personal:
        kwargs.update(personal_call_kwargs(model))
    if local_ollama:
        # One 120 s budget covers preload and the call, so the timeout fires before the browser gives up.
        started = time.monotonic()
        try:
            ollama_mod.preload_ollama_model(model, api_base, api_key, timeout=120)
        except TimeoutError as exc:
            logger.warning("ollama preload timed out model=%s", model)
            return (
                False,
                f'"{model[len("ollama_chat/"):]}" did not finish loading in time. Try again, or pick a smaller model.',
                str(exc),
                True,
            )
        except ollama_mod.OllamaRedirectError as exc:
            logger.warning("ollama preload redirected model=%s status=%s", model, exc.status)
            return False, exc.message, exc.detail, False
        except ollama_mod.OllamaLoadError as exc:
            logger.warning("ollama preload refused model=%s status=%s", model, exc.status)
            name = model[len("ollama_chat/"):]
            if exc.status == 404:
                message = f'Ollama is running, but {name} is not downloaded yet. Run "ollama pull {name}", then try again.'
            else:
                message = f"Ollama could not load {name}: {exc.reason}"
            return False, message, str(exc), False
        except OSError as exc:
            logger.warning("ollama preload failed model=%s: %s", model, exc)
            return (
                False,
                f"Could not reach Ollama at {api_base or ollama_mod.DEFAULT_OLLAMA_BASE}. Start Ollama, then try again.",
                str(exc),
                False,
            )
        kwargs["timeout"] = max(10, 120 - (time.monotonic() - started))
    try:
        resp = litellm.completion(**kwargs)
    except Exception as exc:
        logger.warning("llm connection test failed model=%s: %s", model, exc)
        return (
            False,
            friendly_llm_error(exc, provider=provider, model=model, api_base=api_base),
            str(exc),
            isinstance(exc, litellm.Timeout),
        )
    # Any reply proves the key, endpoint and model work, even an empty one from a model
    # that spent the whole budget thinking.
    return True, completion_text(resp, strip_orphan_think=local_ollama) or "Connection succeeded", "", False


async def health():
    return {
        "status": "ok",
        "agent_runtime": "dbagent",
        "services": {},
        "features": {"temporary_chat": settings.temporary_chat_enabled},
    }


async def models():
    """Selectable LLM models for the UI picker (id, label, provider, availability)."""
    return catalog_payload(current_user())


async def llm_configs():
    """Configuration-oriented model profile list with masked keys only."""
    return _serialize_llm_configs()


async def create_llm_config(req: LlmConfigCreateRequest):
    label = req.label.strip()
    if not label:
        raise HTTPException(400, "label is required")
    _validate_profile_payload(req.provider, req.model, req.api_key, req.api_base)
    owner = current_user()
    if owner is not None and req.shared:
        auth.require_admin()
        owner = None
    if owner is not None:
        _check_personal_model(req.model)
    profile = create_profile(
        label=label,
        provider=req.provider,
        model=req.model,
        api_key=req.api_key,
        api_base=req.api_base,
        enabled=req.enabled,
        owner=owner,
    )
    if req.set_default:
        set_default_profile(profile.id, owner)
    return {**_serialize_llm_configs(), "created_id": profile.id}


async def update_llm_config(profile_id: str, req: LlmConfigUpdateRequest):
    existing, owner = _profile_to_change(profile_id)
    if not existing:
        raise HTTPException(404, "Profile not found or is read-only")

    model = req.model if req.model is not None else existing.model
    api_base = req.api_base if req.api_base is not None else existing.api_base
    store_key = req.api_key
    if req.api_key is None or req.api_key in MASK_SENTINELS:
        # A saved key stays only with the address it was saved with; a new address drops it.
        api_key = reusable_saved_key(existing, existing.provider, api_base, model=model)
        if not api_key:
            store_key = ""
    else:
        api_key = req.api_key
    _validate_profile_payload(existing.provider, model, api_key, api_base)
    if owner is not None:
        _check_personal_model(model)
    try:
        update_profile(
            profile_id,
            label=req.label,
            model=req.model,
            api_key=store_key,
            api_base=req.api_base,
            enabled=req.enabled,
            owner=owner,
        )
    except KeyError:
        raise HTTPException(404, "Profile not found") from None
    if req.set_default:
        set_default_profile(profile_id, owner)
    return _serialize_llm_configs()


async def delete_llm_config(profile_id: str):
    existing, owner = _profile_to_change(profile_id)
    if not existing:
        raise HTTPException(404, "Profile not found or is read-only")
    try:
        delete_profile(profile_id, owner)
    except KeyError:
        raise HTTPException(404, "Profile not found") from None
    return _serialize_llm_configs()


async def set_llm_default(req: SetDefaultRequest):
    # Allow env fallback ids to remain readable via /models, but only stored user
    # profiles can become the JSON-backed shared default.
    owner = current_user()
    if owner is not None and req.shared:
        auth.require_admin()
        owner = None
    try:
        set_default_profile(req.model_id, owner)
    except KeyError:
        raise HTTPException(404, "Default profile must be a user-configured model") from None
    return _serialize_llm_configs()


async def ollama_models(req: OllamaModelsRequest) -> dict:
    if req.api_key and req.api_key not in MASK_SENTINELS:
        api_key = req.api_key
    else:
        profile = _profile_to_change(req.profile_id)[0] if req.profile_id else None
        api_key = reusable_saved_key(profile, "ollama", req.api_base)
    return await in_thread(probe_ollama, req.api_base, api_key)


async def test_llm_config(profile_id: str):
    user_profile, owner = _profile_to_change(profile_id)
    if user_profile:
        ok, message, detail, timed_out = await in_thread(
            _test_profile_connection,
            user_profile.provider,
            user_profile.model,
            user_profile.api_key,
            user_profile.api_base,
            personal=owner is not None,
        )
        return {"ok": ok, "message": message, "detail": detail, "timed_out": timed_out}

    spec = next((item for item in all_specs(current_user()) if item.id == profile_id), None)
    if not spec:
        raise HTTPException(404, "Profile not found")
    ok, message, detail, timed_out = await in_thread(
        _test_profile_connection,
        spec.provider,
        spec.litellm_model,
        spec.api_key,
        spec.api_base,
        personal=spec.personal,
    )
    return {"ok": ok, "message": message, "detail": detail, "timed_out": timed_out}


async def test_llm_config_draft(req: LlmConfigDraftTestRequest):
    profile, owner = _profile_to_change(req.profile_id) if req.profile_id else (None, current_user())
    if owner is not None and req.shared:
        auth.require_admin()
        owner = None
    model = req.model if req.model is not None else (profile.model if profile else "")
    api_base = req.api_base if req.api_base is not None else (profile.api_base if profile else "")
    if req.api_key not in (None, "", *MASK_SENTINELS):
        api_key = req.api_key
    else:
        api_key = reusable_saved_key(profile, req.provider, api_base, model=model)
    _validate_profile_payload(req.provider, model, api_key, api_base)
    if owner is not None:
        _check_personal_model(model)
    ok, message, detail, timed_out = await in_thread(
        _test_profile_connection,
        req.provider,
        model,
        api_key,
        api_base,
        personal=owner is not None,
    )
    return {"ok": ok, "message": message, "detail": detail, "timed_out": timed_out}


async def local_model_status():
    status = _local_model_status()
    if not auth.is_admin():
        status["api_base"] = ""
    return status


async def setup_local_model():
    auth.require_admin()
    status = _local_model_status()
    if not status["downloaded"]:
        _start_local_model_download()
        return {
            "ok": False,
            "message": "download_started",
            "status": _local_model_status(),
            "configs": None,
            "profile_id": "",
        }
    try:
        await in_thread(_ensure_llama_server_running)
        profile = await in_thread(_ensure_local_model_profile)
    except (FileNotFoundError, RuntimeError, TimeoutError, OSError) as exc:
        raise HTTPException(503, str(exc)) from exc
    return {
        "ok": True,
        "message": "ready",
        "status": _local_model_status(),
        "configs": _serialize_llm_configs(),
        "profile_id": profile.id,
    }


def _public_with_write_state(source: DataSource) -> dict:
    try:
        write_state = demo_write_state(source)
    except Exception as exc:  # one broken source must not take the whole catalog down
        logger.warning("Write state unavailable for %s: %s", source.id, exc)
        write_state = None
    return {**source.to_public_dict(), "write_state": write_state}


async def data_sources():
    """Product-facing demo and user connection data source catalog for the chat UI."""
    user = current_user()

    def load() -> list[dict]:  # off the event loop: it connects to each saved Postgres and MySQL
        return [_public_with_write_state(source) for source in list_data_sources(user=user)]

    return {"sources": await in_thread(load)}


async def demo_data_sources():
    """Full demo source catalog, independent of one-click connection state."""
    user = current_user()

    def load() -> list[dict]:
        return [_public_with_write_state(source) for source in list_demo_data_sources(user=user, include_not_ready=False)]

    return {"sources": await in_thread(load)}


def _resolve_timeout_seconds(model_id: Optional[str]) -> float:
    """A local Ollama model may need to reload into memory, which takes far longer than a hosted call."""
    from shared import ollama as ollama_mod

    user = current_user()
    try:
        spec = get_spec(model_id, user) if user else get_spec(model_id)
    except ValueError:
        return 20.0
    if ollama_mod.is_local_ollama_model(spec.litellm_model, spec.api_base):
        return 120.0
    return 20.0


async def resolve_data_source_for_query(req: DataSourceResolveRequest):
    """Pick the most relevant connected data source for a free-form question."""
    if req.temporary and not settings.temporary_chat_enabled:
        raise HTTPException(403, "Temporary Chat is disabled.")
    query = (req.query or "").strip()
    if not query:
        raise HTTPException(400, "query is required")

    sources = await in_thread(list_data_sources, user=current_user(), include_not_ready=False)
    if not sources:
        raise HTTPException(409, "Connect data before asking a question")

    fallback = sources[0]
    if len(sources) == 1:
        return {
            "source": fallback.to_public_dict(),
            "reason": "Only one ready data source is connected.",
        }

    candidates = "\n".join(f"- {_data_source_candidate_text(source)}" for source in sources)
    system_msg = (
        "You route a user's database question to exactly one connected data source. "
        "Use the source name, database name, engine, and description. "
        "Return only compact JSON with keys source_id and reason. "
        "The source_id must exactly match one of the provided ids. "
        "Do not return markdown, commentary, or any text outside the JSON object."
    )
    user_msg = (
        "Connected data sources:\n"
        f"{candidates}\n\n"
        "User question:\n"
        f"{query[:3000]}"
    )

    try:
        raw = await asyncio.wait_for(
            in_thread(
                _call_llm_for_selected_model,
                [{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}],
                req.model,
                0.0,
                # A reasoning model can spend ~150 tokens thinking before the JSON.
                1024,
                temporary=req.temporary,
            ),
            timeout=_resolve_timeout_seconds(req.model),
        )
        parsed = _extract_json_object(raw)
        source_id = str(parsed.get("source_id") or "").strip()
        chosen = next((source for source in sources if source.id == source_id), None)
        reason = str(parsed.get("reason") or "").strip()
        if chosen:
            return {
                "source": chosen.to_public_dict(),
                "reason": reason or "Matched automatically from the question.",
            }
        if not req.temporary:
            logger.warning("data source resolve returned invalid source_id=%r raw=%r", source_id, raw)
        keyword_source, keyword_reason = _keyword_route_data_source(query, sources)
        if keyword_source:
            return {
                "source": keyword_source.to_public_dict(),
                "reason": keyword_reason,
            }
        raise HTTPException(
            408,
            "Auto match could not confidently choose a data source. Please select a database manually.",
        )
    except asyncio.TimeoutError as exc:
        logger.warning("data source resolve timed out")
        raise HTTPException(
            408,
            "Auto match timed out. Please select a database manually.",
        ) from exc
    except HTTPException:
        raise
    except Exception as exc:
        if req.temporary:
            logger.warning("temporary chat data source resolve failed: %s", type(exc).__name__)
        else:
            logger.warning("data source resolve failed: %s", exc)
        keyword_source, keyword_reason = _keyword_route_data_source(query, sources)
        if keyword_source:
            return {
                "source": keyword_source.to_public_dict(),
                "reason": keyword_reason,
            }
        raise HTTPException(
            408,
            "Auto match could not choose a data source. Please select a database manually.",
        ) from exc


async def demo_connections():
    """Demo dataset groups available for one-click data-source setup."""
    return _demo_connections_payload(current_user())


async def save_demo_connection(req: DemoConnectionRequest):
    user = current_user()
    await in_thread(connect_demo_group, req.source_group, user)
    return _demo_connection_payload(req.source_group, user)


async def remove_demo_connection(req: DemoConnectionRequest):
    user = current_user()
    await in_thread(disconnect_demo_group, req.source_group, user)
    return _demo_connection_payload(req.source_group, user)


async def connections():
    """Saved user database connections."""
    user = current_user()

    def load() -> list[dict]:  # off the event loop: it connects to each saved database
        return [connection_public_dict(connection, user) for connection in list_connections(user)]

    return {"connections": await in_thread(load)}


def _check_host(host: Optional[str]) -> None:
    """On a shared server, refuse a local socket: the server's own account could sign in without a password."""
    if multi_user_enabled() and host is not None and not re.fullmatch(r"[A-Za-z0-9._:\[\]-]+", host.strip()):
        raise HTTPException(400, "Enter the database server's name or address as the host.")


async def test_connection(req: ConnectionTestRequest):
    if req.engine in {"postgres", "mysql"}:
        _check_host(req.host)
        from data.connections.validation import (
            build_mysql_dsn,
            build_postgres_dsn,
            validate_mysql_connection,
            validate_postgres_connection,
        )

        if req.engine == "postgres":
            ok, message = await in_thread(
                validate_postgres_connection,
                host=req.host,
                port=req.port,
                database=req.database,
                username=req.username,
                password=req.password,
                sslmode=req.sslmode,
            )
        else:
            ok, message = await in_thread(
                validate_mysql_connection,
                host=req.host,
                port=req.port,
                database=req.database,
                username=req.username,
                password=req.password,
            )
        schema_preview = ""
        if ok:
            try:
                dsn = (
                    build_postgres_dsn(
                        host=req.host,
                        port=req.port,
                        database=req.database,
                        username=req.username,
                        password=req.password,
                        sslmode=req.sslmode,
                    )
                    if req.engine == "postgres"
                    else build_mysql_dsn(
                        host=req.host,
                        port=req.port,
                        database=req.database,
                        username=req.username,
                        password=req.password,
                    )
                )
                schema_source = DataSource(
                    id="connection:draft",
                    source_group="user_connection",
                    engine=req.engine,
                    display_name=req.database or req.host,
                    ready=True,
                    source_type="user_connection",
                    database=req.database,
                    dsn=dsn,
                    connection_id="draft",
                )
                schema_preview = await in_thread(_source_schema_text, schema_source)
            except Exception as exc:
                ok = False
                message = f"Could not read schema: {exc}"
        return {
            "ok": ok,
            "message": message,
            "schema_preview": schema_preview[:4000],
            "path": "",
        }

    user = current_user()
    try:
        path = usable_path(req.path, user)
    except ValueError as exc:
        return {"ok": False, "message": str(exc), "schema_preview": "", "path": ""}
    ok, message, db_path = await in_thread(validate_local_database, req.engine, path)
    source = None
    if ok and db_path is not None:
        source = DataSource(
            id="connection:draft",
            source_group="user_connection",
            engine=req.engine,
            display_name=db_path.stem,
            ready=True,
            source_type="user_connection",
            database=db_path.stem,
            db_path=db_path,
            connection_id="draft",
            description=f"User {req.engine.upper()} local file connection",
        )
    schema_preview = ""
    if source is not None:
        try:
            schema_preview = await in_thread(_source_schema_text, source)
        except Exception as exc:
            ok = False
            message = f"Could not read schema: {exc}"
    return {
        "ok": ok,
        "message": message,
        "schema_preview": schema_preview[:4000],
        "path": "" if db_path is None else db_path.name if user is not None else str(db_path),
    }


async def import_connection_file(
    request: Request,
    engine: ConnectionEngine = Query(...),
    filename: str = Query(...),
):
    user = current_user()
    try:
        ok, message, path = await in_thread(
            _write_imported_database_file,
            engine,
            filename,
            await request.body(),
            user,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"ok": ok, "message": message, "path": Path(path).name if user is not None else path}


async def save_connection(req: ConnectionCreateRequest):
    if req.engine in {"postgres", "mysql"}:
        _check_host(req.host)
    user = current_user()
    try:
        connection = await in_thread(
            create_connection,
            name=req.name,
            engine=req.engine,
            path=req.path,
            host=req.host,
            port=req.port,
            database=req.database,
            username=req.username,
            password=req.password,
            sslmode=req.sslmode,
            user=user,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"connection": await in_thread(connection_public_dict, connection, user)}


async def patch_connection(connection_id: str, req: ConnectionUpdateRequest):
    user = current_user()
    _check_host(req.host or None)  # the form sends "" for a file connection
    try:
        connection = await in_thread(
            update_connection,
            connection_id,
            name=req.name,
            path=req.path,
            host=req.host,
            port=req.port,
            database=req.database,
            username=req.username,
            password=req.password,
            sslmode=req.sslmode,
            user=user,
        )
    except KeyError:
        raise HTTPException(404, "Connection not found") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"connection": await in_thread(connection_public_dict, connection, user)}


async def remove_connection(connection_id: str):
    try:
        await in_thread(delete_connection, connection_id, current_user())
    except KeyError:
        raise HTTPException(404, "Connection not found") from None
    return {"status": "ok"}


async def database_schema(database: str):
    """Return schema text for the data source currently identified by display name."""
    source = await in_thread(_source_for_display_name, database, current_user())
    # Off the event loop: a DuckDB read waits on DuckdbFileLock while a write is open.
    schema = await in_thread(_source_schema_text, source)
    return {
        "database": source.display_name,
        "schema": schema,
        "dialect": source.engine,
    }


async def tasks(limit: int = 200):
    """Return safe, optional example prompts for the bundled demo data sources."""
    user = current_user()
    out = []
    for index, item in enumerate(_read_demo_questions()):
        source_id = str(item.get("source_id") or "")
        try:
            source = resolve_data_source(source_id, user)
        except KeyError:
            continue
        out.append({
            "instance_id": str(item.get("id") or f"demo-{index + 1}"),
            "source_id": source_id,
            "database": source.database or source.display_name,
            "amb_user_query": str(item.get("question") or ""),
            "num_critical_ambiguity": 0,
            "num_knowledge_ambiguity": 0,
            "has_follow_up": False,
        })
        if len(out) >= limit:
            break
    return {"tasks": out, "dataset": "demo"}


async def freechat_start(req: FreechatStartRequest):
    """Create a product chat session over a selected demo data source."""
    if req.temporary and not settings.temporary_chat_enabled:
        raise HTTPException(403, "Temporary Chat is disabled.")
    user = current_user()
    task_id = str(req.task_id) if req.task_id else f"freechat_{uuid.uuid4().hex[:12]}"
    try:
        source = await in_thread(resolve_data_source, req.source_id, user)
    except KeyError:
        raise HTTPException(404, f"Unknown data source: {req.source_id}") from None
    if not source.ready:
        raise HTTPException(409, source.reason or f"Data source is not ready: {source.id}")
    if task_id in _STARTING_FREECHAT_IDS or AGENT_RUNTIME.has_session(task_id):
        starting = task_id in _STARTING_FREECHAT_IDS
        if user is None or (_STARTING_FREECHAT_IDS[task_id] == user if starting else _can_use_task(task_id)):
            raise HTTPException(409, "A chat with this ID already exists.")
        task_id = str(uuid.uuid4())  # another user's id: don't reveal that it is in use
    _STARTING_FREECHAT_IDS[task_id] = user
    try:
        try:
            data_session = await in_thread(create_data_session, source, task_id, temporary=req.temporary)
        except Exception as exc:
            raise HTTPException(500, f"Failed to initialize data source session: {exc}") from exc

        try:
            await AGENT_RUNTIME.init_session(
                task_id=task_id,
                data_session=data_session,
                user_query=req.query,
                model=req.model,
                parent_context=req.parent_context,
                temporary=req.temporary,
                user=user,
            )
        except Exception:
            await in_thread(cleanup_data_session, data_session)
            raise
    finally:
        del _STARTING_FREECHAT_IDS[task_id]

    return {
        "task_id": task_id,
        "mode": "free-chat",
        "source": source.to_public_dict(),
        "user_query": req.query,
    }


async def turn(req: TurnRequest):
    """Run one SQL agent turn and wait for it to finish."""
    try:
        _need_task(req.task_id)
        return await AGENT_RUNTIME.run_turn(
            task_id=req.task_id,
            message=req.message,
            model=req.model,
        )
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


async def answer_user(req: AnswerUserRequest):
    try:
        _need_task(req.task_id)
        answered = await AGENT_RUNTIME.answer_user(req.task_id, req.answer)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from None
    if not answered:
        raise HTTPException(404, "no pending question for this task")
    return {"status": "ok", "task_id": req.task_id}


async def cancel_turn(req: CancelRequest):
    """Stop the in-flight dbagent turn best-effort."""
    hit = _can_use_task(req.task_id) and AGENT_RUNTIME.request_cancel(req.task_id)
    return {"status": "ok" if hit else "no_active_turn", "task_id": req.task_id}


async def confirm_write(req: ConfirmWriteRequest):
    """The user's answer to a write the session is waiting on; accepted once."""
    try:
        _need_task(req.task_id)
        return await AGENT_RUNTIME.confirm_write(req.task_id, req.write_id, req.decision)
    except KeyError as exc:
        raise HTTPException(404, exc.args[0] if exc.args else "Not found") from None
    except (ValueError, WriteConflict) as exc:
        raise HTTPException(409, str(exc)) from None


def _writable_source(source_id: str, user: Optional[User]) -> DataSource:
    try:
        source = resolve_data_source(source_id, user)
    except KeyError:
        raise HTTPException(404, f"Unknown data source: {source_id}") from None
    if not is_writable(source):
        raise HTTPException(409, f"Data source is read-only: {source_id}")
    return source


async def reset_data_source(source_id: str):
    """Restore a demo database to its original data; refused while a chat on it is busy."""
    try:
        source = await in_thread(resolve_data_source, source_id, current_user())
    except KeyError:
        raise HTTPException(404, f"Unknown data source: {source_id}") from None
    if source.source_type == "test_write":
        raise HTTPException(409, f"Reset is only available for demo databases: {source_id}")
    if not is_demo_writable(source):
        raise HTTPException(409, f"Data source is read-only: {source_id}")
    if AGENT_RUNTIME.source_busy(source_key(source)):
        if AGENT_RUNTIME.source_stopping(source_key(source)):
            raise HTTPException(409, "The stopped chat is still finishing; try again in a few seconds.")
        raise HTTPException(409, f"Finish or stop the chat using {source.display_name} first.")
    ids = await in_thread(reset_demo_source, source)
    return {"source_id": source.id, "reset_write_ids": ids}


async def revert_writes(req: RevertRequest):
    """Plan reverting these writes (changes no data); works without a live session."""
    source = await in_thread(_writable_source, req.source_id, current_user())
    if is_demo_writable(source):
        await in_thread(open_demo_copy, source)  # recovers a vanished copy and marks its writes reset
    service = service_for(source)
    try:
        plan = await in_thread(service.plan_revert, req.write_ids)
    except KeyError as exc:
        raise HTTPException(404, f"Unknown write: {exc.args[0] if exc.args else ''}") from None
    except (ValueError, WriteRejected) as exc:
        raise HTTPException(409, str(exc)) from None
    if plan.status == "blocked":
        service.forget_plan(plan.id)  # it can never be executed
    return plan_payload(plan, source.id)


async def confirm_revert(req: ConfirmRevertRequest):
    source = await in_thread(_writable_source, req.source_id, current_user())
    if is_demo_writable(source):
        await in_thread(open_demo_copy, source)
    try:
        return await AGENT_RUNTIME.confirm_revert(source, req.revert_id, req.decision)
    except KeyError:
        raise HTTPException(404, f"Revert {req.revert_id} is not waiting for confirmation.") from None
    except (ValueError, WriteConflict, WriteRejected) as exc:
        raise HTTPException(409, str(exc)) from None


async def list_writes(task_id: str, source_id: str):
    """This task's writes and their status, so a reloaded client can rebuild (and answer) its cards."""
    try:
        source = await in_thread(resolve_data_source, source_id, current_user())
    except KeyError:
        raise HTTPException(404, f"Unknown data source: {source_id}") from None
    if not is_writable(source):
        return {"writes": []}
    records = service_for(source).log.for_task(task_id)
    return {"writes": [write_summary(r) for r in sorted(records, key=lambda r: int(r.id[1:]))]}


_TITLE_MAX_WORDS = 10


def _short_title(out: str) -> str:
    """The first line of the reply, or "" when it is too long to be a title.

    A long first line is reasoning the model ran out of tokens inside (qwen3 on Ollama can spend
    over 2,000 tokens thinking about a title); "" lets the sidebar keep the question instead.
    """
    line = out.splitlines()[0].strip().strip("\"'").strip() if out else ""
    return "" if len(line.split()) > _TITLE_MAX_WORDS else line


async def title(req: TitleRequest):
    """Generate a short conversation title."""
    text = (req.text or "").strip()
    if not text:
        return {"title": ""}
    try:
        out = await in_thread(
            _call_llm_for_selected_model,
            [
                {
                    "role": "system",
                    "content": (
                        "You write very short titles that summarize a database "
                        "question in 3 to 6 words. Reply with the title only, "
                        "no quotes, no punctuation, Title Case."
                    ),
                },
                {"role": "user", "content": text[:2000]},
            ],
            req.model,
            0.0,
            512,
        )
        title_text = _short_title(out)
    except Exception as exc:
        logger.warning("title generation failed: %s", exc)
        title_text = ""
    return {"title": title_text}


async def analyze(req: AnalyzeRequest):
    """Analyze a query result in plain language."""
    if not (req.question or "").strip() or not (req.result or "").strip():
        return {"analysis": ""}
    user_parts = [f"User question:\n{req.question[:2000]}"]
    if (req.sql or "").strip():
        user_parts.append(f"\nSQL that produced the result:\n{req.sql.strip()[:4000]}")
    user_parts.append(f"\nQuery result:\n{req.result[:6000]}")
    try:
        out = await in_thread(
            _call_llm_for_selected_model,
            [
                {
                    "role": "system",
                    "content": (
                        "You are a data analyst. Given a user's question, SQL, "
                        "and result, write a concise plain-language analysis. "
                        "Directly answer the question and call out key numbers."
                    ),
                },
                {"role": "user", "content": "\n".join(user_parts)},
            ],
            req.model,
            0.2,
            2048,
        )
    except Exception as exc:
        if req.model:
            fallback_model = default_model_id(current_user())
            if fallback_model and fallback_model != req.model:
                logger.warning(
                    "result analysis failed with selected model %s, retrying default %s: %s",
                    req.model,
                    fallback_model,
                    exc,
                )
                try:
                    out = await in_thread(
                        _call_llm_for_selected_model,
                        [
                            {
                                "role": "system",
                                "content": (
                                    "You are a data analyst. Given a user's question, SQL, "
                                    "and result, write a concise plain-language analysis. "
                                    "Directly answer the question and call out key numbers."
                                ),
                            },
                            {"role": "user", "content": "\n".join(user_parts)},
                        ],
                        fallback_model,
                        0.2,
                        2048,
                    )
                except Exception as fallback_exc:
                    logger.exception("result analysis fallback failed: %s", fallback_exc)
                    raise HTTPException(502, _llm_error_detail(fallback_exc, "analysis failed")) from fallback_exc
            else:
                logger.exception("result analysis failed: %s", exc)
                raise HTTPException(502, _llm_error_detail(exc, "analysis failed")) from exc
        else:
            logger.exception("result analysis failed: %s", exc)
            raise HTTPException(502, _llm_error_detail(exc, "analysis failed")) from exc
    return {"analysis": out}


async def branch_answer(req: BranchAnswerRequest):
    """Answer a manual canvas branch without starting the agent/tool loop."""
    question = (req.question or "").strip()
    if not question:
        raise HTTPException(400, "question is required")

    system_msg = (
        "You answer a local follow-up from a canvas card. Answer only the user's "
        "new question using the provided parent-thread context. Do not plan or "
        "call tools, do not invent database results, and do not continue the full "
        "agent workflow. If the answer requires fresh SQL execution or unavailable "
        "data, say that briefly and explain what can be concluded from the context."
    )
    user_msg = (
        "Parent-thread context:\n"
        f'"""\n{(req.parent_context or "").strip() or "(no parent context provided)"}\n"""\n\n'
        "User's local branch question:\n"
        f'"""\n{question}\n"""\n\n'
        "Respond with the direct answer only."
    )

    try:
        answer = await in_thread(
            _call_llm_for_selected_model,
            [{"role": "system", "content": system_msg}, {"role": "user", "content": user_msg}],
            req.model,
            0.2,
            900,
        )
    except Exception as exc:
        logger.warning("branch_answer LLM call failed: %s", exc)
        # The raw error can name the shared model's address.
        raw = "branch answer failed" if multi_user_enabled() else f"branch answer failed: {exc}"
        raise HTTPException(502, _llm_error_detail(exc, raw))

    return {"answer": answer}


async def visualize(req: VisualizationRequest):
    """Get an LLM-generated chart specification for a result table."""
    if not (req.result or "").strip() or not (req.prompt or "").strip():
        return {"spec": {}}
    user_parts = [f"User question:\n{req.question[:2000]}"] if req.question else []
    if (req.sql or "").strip():
        user_parts.append(f"\nSQL that produced the result:\n{req.sql.strip()[:4000]}")
    user_parts.append(f"\nQuery result table text:\n{req.result[:6000]}")
    user_parts.append(f"\nRequested visualization:\n{req.prompt[:1000]}")
    try:
        raw = await in_thread(
            _call_llm_for_selected_model,
            [
                {
                    "role": "system",
                    "content": (
                        "Choose a chart specification for a SQL result table. "
                        "Return JSON only with this schema: "
                        '{"chart_type":"bar|line|scatter|histogram","title":"short title",'
                        '"x_key":"exact column name or null","y_key":"exact column name or null",'
                        '"value_key":"exact column name or null","x_label":"short axis label",'
                        '"y_label":"short axis label","reason":"one short sentence",'
                        '"style":{"accent":"teal","background":"soft neutral","border":"light",'
                        '"radius":"large","font":"clean minimal","density":"comfortable"}}.'
                    ),
                },
                {"role": "user", "content": "\n".join(user_parts)},
            ],
            req.model,
            0.1,
            1024,
        )
        spec = json.loads(raw) if raw else {}
    except Exception as exc:
        logger.warning("visualization suggestion failed: %s", exc)
        raise HTTPException(502, _llm_error_detail(exc, "visualization suggestion failed"))
    return {"spec": spec}


def _parse_last_event_id(value: str | None) -> int:
    if not value:
        return -1
    try:
        return int(value)
    except ValueError:
        return -1


def _sse_event(index: int, event: dict[str, Any]) -> bytes:
    return f"id: {index}\ndata: {hide_server_paths(json.dumps(event, default=str))}\n\n".encode()


async def events_proxy(task_id: str, request: Request):
    """Stream dbagent runtime events to the browser."""

    try:
        _need_task(task_id)
        AGENT_RUNTIME.public_state(task_id)
    except KeyError:
        # An open-forever stream for a dead task holds one of the browser's
        # six per-host connections; fail fast instead.
        raise HTTPException(404, f"unknown task {task_id}") from None

    async def gen():
        last_seen = _parse_last_event_id(request.headers.get("last-event-id"))
        q = await AGENT_RUNTIME.event_bus.subscribe(task_id)
        yield b": connected\n\n"
        high_water = last_seen
        try:
            try:
                state = AGENT_RUNTIME.public_state(task_id)
                replay_events = list(state.get("agent_events") or [])
            except KeyError:
                replay_events = []
            for index, evt in enumerate(replay_events):
                if index <= last_seen:
                    continue
                yield _sse_event(index, evt)
                high_water = index

            while await asyncio.to_thread(auth.still_signed_in):
                try:
                    item = await asyncio.wait_for(q.get(), timeout=20.0)
                    if item.index <= high_water:
                        continue
                    yield _sse_event(item.index, item.payload)
                    high_water = item.index
                except asyncio.TimeoutError:
                    yield b": keepalive\n\n"
        except asyncio.CancelledError:
            raise
        finally:
            AGENT_RUNTIME.event_bus.unsubscribe(task_id, q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store",
        "X-Accel-Buffering": "no",
    })


# Browser origins allowed to open the event socket. CORS doesn't apply to
# WebSockets, so without this any web page could read agent events from
# localhost. "null" is the Electron file:// origin; no Origin = non-browser.
_WS_ALLOWED_ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173", "null"}
_WS_PING_SECONDS = 20.0


async def events_socket(websocket: WebSocket):
    """One WebSocket per browser tab, multiplexing the events of many tasks.

    Client -> server:
      {"op": "subscribe", "task_id": "...", "after": <last index seen, -1 for all>}
      {"op": "unsubscribe", "task_id": "..."}
    Server -> client:
      {"task_id": "...", "index": n, "event": {...}}   replayed, then live
      {"task_id": "...", "type": "not_found"}         unknown task (e.g. after a backend restart)
      {"type": "ping"}                                 keepalive when idle

    Replaces one SSE stream per task: browsers allow only six HTTP/1.1
    connections per host, so many running chats starved every other request.
    """
    origin = websocket.headers.get("origin")
    # In multi-user mode LoginMiddleware has already checked the login and the origin.
    if not multi_user_enabled() and origin is not None and origin not in _WS_ALLOWED_ORIGINS:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    auth.track_socket(websocket)
    try:
        # Signing out closes the sockets it can see; one that was still opening has to notice by itself.
        if not multi_user_enabled() or await asyncio.to_thread(auth.still_signed_in):
            await _serve_events(websocket)
        else:
            with suppress(RuntimeError):  # already closed by the sign-out
                await websocket.close(code=1008)
    finally:
        auth.untrack_socket(websocket)


async def _serve_events(websocket: WebSocket) -> None:
    outbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    forwarders: dict[str, asyncio.Task] = {}

    async def forward(task_id: str, after: int) -> None:
        bus = AGENT_RUNTIME.event_bus
        q = await bus.subscribe(task_id)  # subscribe before replay so nothing slips between
        try:
            try:
                _need_task(task_id)
                replay = list(AGENT_RUNTIME.public_state(task_id).get("agent_events") or [])
            except KeyError:
                await outbox.put({"task_id": task_id, "type": "not_found"})
                return
            high_water = after
            for index, evt in enumerate(replay):
                if index > high_water:
                    await outbox.put({"task_id": task_id, "index": index, "event": evt})
                    high_water = index
            while True:
                item = await q.get()
                if item.index > high_water:
                    await outbox.put({"task_id": task_id, "index": item.index, "event": item.payload})
                    high_water = item.index
        finally:
            bus.unsubscribe(task_id, q)

    def stop(task_id: str) -> None:
        task = forwarders.pop(task_id, None)
        if task:
            task.cancel()

    async def writer() -> None:
        while True:
            try:
                msg = await asyncio.wait_for(outbox.get(), timeout=_WS_PING_SECONDS)
            except asyncio.TimeoutError:
                msg = {"type": "ping"}
            await websocket.send_text(hide_server_paths(json.dumps(msg, default=str)))

    writer_task = asyncio.create_task(writer())
    try:
        while True:
            try:
                msg = json.loads(await websocket.receive_text())
            except (ValueError, TypeError):
                continue
            if not isinstance(msg, dict):
                continue
            task_id = msg.get("task_id")
            if not isinstance(task_id, str) or not task_id:
                continue
            if msg.get("op") == "subscribe":
                after = msg.get("after")
                stop(task_id)
                forwarders[task_id] = asyncio.create_task(
                    forward(task_id, after if isinstance(after, int) else -1)
                )
            elif msg.get("op") == "unsubscribe":
                stop(task_id)
    except WebSocketDisconnect:
        pass
    finally:
        writer_task.cancel()
        for task_id in list(forwarders):
            stop(task_id)


async def session_snapshot(task_id: str, response: Response):
    try:
        response.headers["Cache-Control"] = "no-store"
        _need_task(task_id)
        return AGENT_RUNTIME.session_response(task_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from None


async def cleanup(task_id: str):
    if _can_use_task(task_id):
        AGENT_RUNTIME.cleanup(task_id)
    return {"status": "ok", "task_id": task_id}
