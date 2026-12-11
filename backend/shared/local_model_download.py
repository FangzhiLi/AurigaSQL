"""Downloads the local model when AurigaSQL runs from source. The desktop app already has the file."""

from __future__ import annotations

import hashlib
import logging
import os
import ssl
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

URL = "https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/main/Qwen3.5-2B-Q4_K_M.gguf"
SHA256 = "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"
SIZE_BYTES = 1_280_835_840
WORKERS = max(1, min(8, int(os.getenv("AURIGASQL_LOCAL_MODEL_DOWNLOAD_WORKERS", "").strip() or 4)))

_lock = threading.Lock()
_state: dict[str, Any] = {
    "downloading": False, "bytes_downloaded": 0, "total_bytes": 0, "started_at": 0.0, "updated_at": 0.0,
    "speed_bps": 0.0, "error": "",
}


def progress() -> dict[str, Any]:
    with _lock:
        return dict(_state)


def start(model_path: Path) -> None:
    with _lock:
        if _state["downloading"]:
            return
        now = time.time()
        _state.update(
            downloading=True, bytes_downloaded=0, total_bytes=SIZE_BYTES, started_at=now, updated_at=now,
            speed_bps=0.0, error="",
        )
    threading.Thread(target=_download, args=(model_path,), name="aurigasql-local-model-download", daemon=True).start()


def _check(path: Path) -> None:
    with open(path, "rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != SHA256:
            raise RuntimeError("The downloaded model is damaged. Try again.")


def _https_context() -> ssl.SSLContext:
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _download_headers() -> dict[str, str]:
    return {"User-Agent": "AurigaSQL/0.1"}


def _remote_model_size() -> int:
    req = urllib.request.Request(URL, headers=_download_headers(), method="HEAD")
    with urllib.request.urlopen(req, timeout=45, context=_https_context()) as resp:
        return int(resp.headers.get("Content-Length") or SIZE_BYTES)


def _record_download_progress(downloaded: int, total: int, started_at: float) -> None:
    now = time.time()
    elapsed = max(0.001, now - started_at)
    with _lock:
        _state.update(
            bytes_downloaded=downloaded,
            total_bytes=total,
            updated_at=now,
            speed_bps=downloaded / elapsed,
        )


def _download_single(model_path: Path, total: int, started_at: float) -> Path:
    part_path = model_path.with_suffix(model_path.suffix + ".part")
    existing = part_path.stat().st_size if part_path.exists() else 0
    headers = _download_headers()
    mode = "wb"
    if 0 < existing < total:
        headers["Range"] = f"bytes={existing}-"
        mode = "ab"
    elif existing >= total:
        return part_path
    req = urllib.request.Request(URL, headers=headers)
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


def _download_parallel(model_path: Path, total: int, started_at: float) -> Path:
    segment_dir = model_path.with_suffix(model_path.suffix + ".parts")
    segment_dir.mkdir(parents=True, exist_ok=True)
    worker_count = max(1, min(WORKERS, total // (16 * 1024 * 1024) or 1))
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
        req = urllib.request.Request(URL, headers=headers)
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


def _download(model_path: Path) -> None:
    model_path.parent.mkdir(parents=True, exist_ok=True)
    started_at = time.time()
    try:
        total = _remote_model_size()
        with _lock:
            _state.update(
                downloading=True,
                bytes_downloaded=0,
                total_bytes=total,
                started_at=started_at,
                updated_at=started_at,
                speed_bps=0.0,
                error="",
            )
        try:
            part_path = _download_parallel(model_path, total, started_at)
        except Exception as exc:
            logger.info("Parallel local model download failed, falling back to single stream: %s", exc)
            part_path = _download_single(model_path, total, started_at)
        _check(part_path)
        os.replace(part_path, model_path)
        with _lock:
            _state.update(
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
        with _lock:
            _state.update(downloading=False, updated_at=time.time(), speed_bps=0.0, error=str(exc))
        logger.warning("Local model download failed: %s", exc)
