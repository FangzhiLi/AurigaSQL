# Desktop packaging

The desktop app bundles a curated SQLite demo subset rather than the complete
BIRD and BIRD-Interact source datasets.

## Demo datasets

`datasets/demo/` is tracked in Git so a fresh checkout can build and run the
product without access to the original benchmark datasets. It contains:

- selected native BIRD SQLite databases;
- selected BIRD-Interact databases converted from PostgreSQL to SQLite;
- public BIRD-Interact column meanings and external knowledge;
- a safe example-question file without evaluation answers or test cases;
- a conversion report with table and row counts.

Regenerate it only when changing the curated demo subset. Start the
BIRD-Interact Lite PostgreSQL image, then run:

```bash
docker compose -f tools/demo-data/docker-compose.yml up -d postgresql
python tools/demo-data/build_demo_datasets.py
```

## What is in the app

An Electron window, and the same backend a server runs, in login mode. The window opens the backend's own address
(`http://127.0.0.1:<port>`), so the page, the sign-in and the API are exactly those of a server.

| Folder in the app | From |
| --- | --- |
| `backend/` | `backend/` and `src/`, built by PyInstaller with the versions in `requirements.lock` |
| `frontend/` | `frontend/dist` |
| `datasets/demo/` | `datasets/demo` |
| `llama.cpp/` | the official llama.cpp release named in `prepare.py` |
| `models/` | Qwen3.5 2B, named in `backend/shared/local_model_download.py` |

The backend starts `llama-server` with a new random key each time, and stops when the window's end of its stdin
closes, so nothing is left running even if the app is killed. What people save is in `~/Library/Application
Support/AurigaSQL`, `%APPDATA%\AurigaSQL` or `~/.config/AurigaSQL`, with the logs under `logs/`. It stays there when
the app is removed or replaced by a newer one.

## Build

A package can only be built on the system it is for. It needs [uv](https://docs.astral.sh/uv/) and Node 22. The
Python has to be uv's own: the app carries it along, and one from a Linux distribution brings an old SQLite with it.

```bash
uv venv --managed-python --python 3.11.15 .venv && source .venv/bin/activate
uv pip install --require-hashes -r backend/packaging/requirements.lock
cd frontend
npm ci
npm run prepare:desktop   # the backend, llama.cpp and the model, into electron-resources/
npm run dist:desktop      # the installers, into release/
```

`npm run pack:desktop` stops at the unpacked app, which is quicker for trying something out.

GitHub does this for Mac (Apple silicon and Intel), Windows and Linux, and tests every installer: push a branch named
`desktop/<anything>` or a tag `desktop-v<version>`, and take the packages from the run. Nothing is published by itself.

## Test

```bash
python backend/packaging/smoke_test.py frontend/release/linux-unpacked/resources
node backend/packaging/window_test.mjs /opt/AurigaSQL/aurigasql pictures
```

The first checks the packed files: sign-in, two people kept apart, demo databases, a question to the bundled model,
and that nothing keeps running after quitting or a crash. The second opens the real window, does the same as a
person would and takes pictures. On Linux, the unpacked app needs `APP_ARGS=--no-sandbox` for the second one, because
only the installed package may use the sandbox.

## Change something

- **Dependencies:** edit `backend/requirements.txt`, then run from the repository root:

  ```bash
  uv pip compile backend/requirements.txt backend/requirements-build.txt pyproject.toml --universal \
    --python-version 3.11 --generate-hashes --no-annotate \
    --custom-compile-command "see backend/packaging/README.md" -o backend/packaging/requirements.lock
  ```

- **llama.cpp or the model:** change the name and the SHA-256 together. The release page of llama.cpp lists its
  checksums.
- **Icons:** `tools/desktop-icons/build_icons.py` makes them from `frontend/src/assets/auriga-logo.svg`.
- **Signing:** with an Apple Developer ID, set `CSC_LINK`, `CSC_KEY_PASSWORD`, `APPLE_ID`,
  `APPLE_APP_SPECIFIC_PASSWORD` and `APPLE_TEAM_ID`, and the Mac app is signed and notarized. With a Windows
  certificate, set `WIN_CSC_LINK` and `WIN_CSC_KEY_PASSWORD`.
