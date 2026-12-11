"""Collect what the desktop app carries besides its window, for the system this runs on.

    python backend/packaging/prepare.py            # everything
    python backend/packaging/prepare.py backend    # one part: backend, llama.cpp or model

It fills frontend/electron-resources/, which electron-builder then packs:

    backend/    the Python backend, built with PyInstaller (Python 3.11, requirements.lock)
    llama.cpp/  llama-server and its libraries, from the official llama.cpp release
    models/     the Qwen model
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "frontend" / "electron-resources"
CACHE = REPO / "build" / "desktop-downloads"

sys.path.insert(0, str(REPO / "backend"))
from shared import local_model_download as model  # noqa: E402  (its address and checksum have one home)

LLAMA_RELEASE = "b13146"
# (system, processor): file of the release and its SHA-256. These builds also run without a graphics card.
LLAMA_FILES = {
    ("darwin", "arm64"): ("macos-arm64.tar.gz", "e00958feecabd205a904fe6a3bab7083ec39bd47ee2915cb926d810cda1f8c32"),
    ("darwin", "x64"): ("macos-x64.tar.gz", "d55d0dcdec3bc1ae737c3f37cfd5c715173a4d2b69cc09ae111c39359f376fe1"),
    ("win32", "x64"): ("win-vulkan-x64.zip", "58b409381586c749e74fca92e13223056a1723180e15600c27fc421a69b32257"),
    ("linux", "x64"): ("ubuntu-vulkan-x64.tar.gz", "fddf8052d740f6c072e2deff3a9e8d8194a7f6a51ef57330d97eb7f51c3db331"),
    ("linux", "arm64"): (
        "ubuntu-vulkan-arm64.tar.gz", "7b801007e62dfe3bf4849838155e053adde77183c9f53cf0df4b6ece77999c17",
    ),
}
# What llama.cpp needs and a fresh system may not have. It looks in its own folder first.
MISSING_LIBRARIES = {
    "win32": ("System32", ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")),
    "linux": ("/usr/lib", ("libgomp.so.1",)),
}

HIDDEN_IMPORTS = (
    "api.app", "runtime.runtime", "data.bundled_demo",
    "data.engines.sqlite", "data.engines.duckdb", "data.engines.postgres", "data.engines.mysql",
    "dbagent.agents.sql_agent", "dbagent.agents.dbtools", "dbagent.agents.interaction_tools",
    "tiktoken_ext.openai_public",
)
# Build tools that get swept up. The app doesn't use them, and on a Mac they stopped it from starting.
EXCLUDED = ("pkg_resources", "setuptools", "pip")
COLLECT_ALL = ("litellm", "sqlglot", "tiktoken", "pydantic_settings", "psycopg_binary")

# LiteLLM brings the admin website of its own server, which we don't run.
UNUSED = ("litellm/proxy/_experimental/out",)


def this_system() -> tuple[str, str]:
    processor = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(platform.machine().lower(), "")
    return sys.platform, processor


def fetch(url: str, sha256: str) -> Path:
    """Download once; a file with another checksum is never used."""
    target = CACHE / url.rsplit("/", 1)[1]
    if target.is_file() and _sha256(target) == sha256:
        return target
    CACHE.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    print(f"Downloading {url}", flush=True)
    with urllib.request.urlopen(url, timeout=60) as response, open(partial, "wb") as file:
        shutil.copyfileobj(response, file, 1 << 20)
    if (actual := _sha256(partial)) != sha256:
        partial.unlink()
        raise SystemExit(f"{url} has checksum {actual}, expected {sha256}")
    partial.replace(target)
    return target


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _fresh(name: str) -> Path:
    folder = OUT / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    return folder


def prepare_llama() -> None:
    system = this_system()
    if system not in LLAMA_FILES:
        raise SystemExit(f"No llama.cpp build is listed for {system}")
    suffix, sha256 = LLAMA_FILES[system]
    base = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_RELEASE}"
    archive = fetch(f"{base}/llama-{LLAMA_RELEASE}-bin-{suffix}", sha256)
    target = _fresh("llama.cpp")
    with tempfile.TemporaryDirectory() as temp:
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(temp)
        else:
            with tarfile.open(archive) as bundle:
                bundle.extractall(temp, filter="data")
        server = next(Path(temp).rglob("llama-server.exe" if sys.platform == "win32" else "llama-server"))
        for item in server.parent.iterdir():
            if _needed(item, server):
                shutil.copy2(item, target / item.name, follow_symlinks=False)
    folder, names = MISSING_LIBRARIES.get(sys.platform, ("", ()))
    for name in names:
        found = Path(os.getenv("SystemRoot", "/"), folder)
        shutil.copy2(found / name if sys.platform == "win32" else next(found.glob(f"*-linux-gnu/{name}")), target / name)
    subprocess.run([str(target / server.name), "--version"], check=True)


def _needed(item: Path, server: Path) -> bool:
    if item == server or item.name.startswith("LICENSE"):
        return True
    is_library = ".so" in item.name or item.suffix in {".dylib", ".dll"}
    return is_library and ("-impl" not in item.name or "server-impl" in item.name)  # the other tools' own code


def prepare_model() -> None:
    source = fetch(model.URL, model.SHA256)
    target = _fresh("models") / source.name
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)
    shutil.copy2(Path(__file__).with_name("MODEL_LICENSE.txt"), target.with_name("LICENSE.txt"))


def prepare_backend() -> None:
    if sys.version_info[:2] != (3, 11):
        raise SystemExit(f"Build the backend with Python 3.11, not {platform.python_version()}")
    work = REPO / "build" / "pyinstaller"
    shutil.rmtree(OUT / "backend", ignore_errors=True)
    options = ["--clean", "--noconfirm", "--onedir", "--name", "aurigasql-bff"]
    options += ["--distpath", str(work / "dist"), "--workpath", str(work), "--specpath", str(work)]
    options += ["--paths", str(REPO / "backend"), "--paths", str(REPO / "src")]
    for name in HIDDEN_IMPORTS:
        options += ["--hidden-import", name]
    for name in EXCLUDED:
        options += ["--exclude-module", name]
    for name in COLLECT_ALL:
        options += ["--collect-all", name]
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", *options, str(Path(__file__).with_name("aurigasql_bff.py"))],
        check=True, cwd=REPO, env={**os.environ, "PYINSTALLER_CONFIG_DIR": str(work / "cache")},
    )
    for unused in UNUSED:
        shutil.rmtree(work / "dist" / "aurigasql-bff" / "_internal" / unused)
    OUT.mkdir(parents=True, exist_ok=True)
    shutil.move(work / "dist" / "aurigasql-bff", OUT / "backend")


PARTS = {"backend": prepare_backend, "llama.cpp": prepare_llama, "model": prepare_model}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("parts", nargs="*", metavar="part", help=", ".join(PARTS))
    chosen = parser.parse_args().parts or list(PARTS)
    if unknown := set(chosen) - set(PARTS):
        parser.error(f"unknown part: {', '.join(sorted(unknown))}")
    for name in chosen:
        PARTS[name]()


if __name__ == "__main__":
    main()
