# AurigaSQL

AurigaSQL is a SQL agent for exploring databases with natural
language. It combines a React chat and canvas interface, a FastAPI backend, and
a reusable Python SQL agent that inspects schemas, runs read-only queries, and
returns the final SQL together with its result.

The repository includes curated demo databases, so a fresh checkout can be run
without downloading benchmark datasets or configuring a database server.

## Features

- Chat and canvas workflows for database questions and follow-up analysis
- Schema inspection, query validation, SQL execution, and result previews
- Built-in SQLite demo databases derived from BIRD and BIRD-Interact
- User connections for SQLite, DuckDB, PostgreSQL, and MySQL
- Model profiles for OpenAI, Gemini, Z.AI, Anthropic, MiniMax, xAI, Ollama, and
  other OpenAI-compatible endpoints
- Web development mode and an Electron desktop application
- A local Qwen model that needs no API key, included in the desktop application

## Benchmark Details

Token usage, run time, and API cost for the experiments in the AurigaSQL paper
(BIRD, Spider2-dbt, and BIRD-Interact-A Lite) are in [`benchmarks/`](benchmarks/).

## Architecture

The browser and Electron renderer communicate only with the FastAPI BFF. The
BFF owns application state, database sessions, model profiles, and the SQL agent
runtime.

```text
React / Electron frontend
          |
          | HTTP + SSE
          v
FastAPI BFF (backend/api)
          |
          +-- session orchestration (backend/runtime)
          +-- database connections and engines (backend/data)
          +-- model configuration (backend/shared)
          |
          v
SQL agent and tools (src/dbagent)
```

Repository layout:

```text
frontend/          React, Vite, and Electron application
backend/api/       HTTP and SSE API
backend/runtime/   Agent sessions, event streaming, and conversation state
backend/data/      Demo catalog, saved connections, and database engines
backend/shared/    Configuration, model profiles, and LiteLLM integration
backend/packaging/ PyInstaller and desktop packaging scripts
src/dbagent/       Reusable SQL agent, connectors, and database tools
datasets/demo/     Curated databases and public knowledge bundled with the app
tools/demo-data/   Demo dataset regeneration utility
```

Product-specific behavior belongs under `backend/`; `src/dbagent/` should stay
usable as the lower-level agent package.

## Requirements

- Python 3.11 or newer
- Node.js `^20.19.0` or `>=22.12.0`
- npm

PostgreSQL, MySQL, Ollama, and the local model are optional. They are needed
only when you choose those connection or model types.

## Quick Start

### 1. Install the backend

From the repository root, create the runtime environment expected by the start
script:

```bash
python3.11 -m venv backend/.venv-runtime
source backend/.venv-runtime/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
python -m pip install -r backend/requirements.txt
```

Optional development overrides are documented in `.env.example`. You do not
need to create a `.env` file for the bundled demo.

### 2. Install the frontend

```bash
cd frontend
npm ci
cd ..
```

### 3. Start AurigaSQL

Start the BFF from the repository root:

```bash
bash backend/scripts/start_services.sh
```

Then start Vite in a second terminal:

```bash
cd frontend
npm run dev
```

Open `http://127.0.0.1:5173`. The BFF listens on
`http://127.0.0.1:6003`.

The backend log is written to `backend/logs/services/api.log`.

## Configure a Model

Open **Settings** in AurigaSQL, add a model profile, test the connection, and set
it as the default. Cloud providers require an API key. Ollama and other local
OpenAI-compatible services can use a base URL without a key when the service
allows it.

Model profiles and saved database connections are stored in AurigaSQL's local
user-data directory, outside the Git repository. API keys are masked in API
responses, but the local profile file is not an operating-system keychain; keep
your user account and data directory private.

For environment-based development overrides, copy only the settings you need
from `.env.example` into a local `.env`. Never commit real credentials.

## Connect Data

Use **Connect data** in the application to add:

- a local SQLite database (`.sqlite`, `.sqlite3`, or `.db`)
- a local DuckDB database (`.duckdb`)
- a PostgreSQL server
- a MySQL server

AurigaSQL validates a connection before saving it. Agent database tools are
designed for schema exploration and read-only query execution; still use a
least-privilege database account for network databases.

The bundled demo catalog is defined by `datasets/demo/manifest.json`. Its source
and license notices are in `datasets/demo/README.md`.

## Share One Server

By default AurigaSQL is for one person, with no login. To let several people use
one server at the same time, turn on multi-user mode. Each person enters a name
and gets their own chats, demo databases, connections, uploaded files, and
models. Models and keys set up by an admin can be used by everyone; nobody else
can see those keys.

1. Build the frontend. In multi-user mode the backend serves it, so Vite is not
   needed.

   ```bash
   cd frontend && npm run build && cd ..
   ```

2. Add these to `.env` in the repository root:

   ```bash
   AURIGASQL_MULTI_USER=true
   AURIGASQL_ADMIN_CODE=choose-a-long-code
   ```

3. Start the backend on an address other computers can reach:

   ```bash
   SERVICE_HOST=0.0.0.0 bash backend/scripts/start_services.sh
   ```

4. Open `http://<server address>:6003` (not port 5173).

Before you share it:

- **There are no passwords.** Anyone who can open the page can enter someone
  else's name and see their data. People do not get in each other's way, but the
  login does not protect them from someone who means to look. Use it only on a
  network or VPN where you trust everyone, never on the public internet.
- The admin code lets a person manage the shared models. Without
  `AURIGASQL_ADMIN_CODE`, shared models can be changed only on the server.
- Run one backend process. Several workers would not see each other's chats.
- Behind a reverse proxy, pass WebSockets through and set `AURIGASQL_PUBLIC_URL`
  to the address people open, for example `https://auriga.example.com`.
- Two people who connect to the same PostgreSQL or MySQL server work on the same
  real data. Only the demo databases and uploaded files are copied per person.

Each person's data is in `backend/users/`, or `users/` inside
`AURIGASQL_USER_DATA_DIR`. Data from before multi-user mode was turned on stays
where it is and comes back when you turn it off.

## Development Commands

Backend health check:

```bash
curl http://127.0.0.1:6003/health
```

Frontend checks:

```bash
cd frontend
npm run typecheck
npm test
npm run build
```

Run the Electron shell against the development frontend:

```bash
cd frontend
npm run dev:desktop
```

Set `VITE_BFF_BASE_URL` in `frontend/.env.local` only when the BFF is not running
at `http://127.0.0.1:6003`.

## Desktop App

The desktop app is the same code in a window of its own, with the sign-in page, the demo databases and a small
language model (Qwen3.5 2B) inside. It needs no API key, no server and no internet connection. People can still add
their own models and databases in it.

| System | Package | Needs |
| --- | --- | --- |
| Mac with Apple silicon (M1 or newer) | `mac-arm64.dmg` | macOS 13.3 |
| Mac with an Intel processor | `mac-x64.dmg` | macOS 13.3 |
| Windows, 64-bit Intel or AMD | `.exe` | Windows 10 |
| Linux, 64-bit Intel or AMD | `.deb`, `.AppImage` | Ubuntu 22.04 or as recent |

Each needs about 4 GB of disk space to install and 8 GB of memory. The model is small: it handles simple questions
about one or two tables and is often wrong on harder ones. Choose a larger model in Settings for real work. On an Intel
Mac it runs on the processor alone, so answers take longer.

To see which Mac you have, choose **About This Mac** in the Apple menu: it names a **Chip** (Apple silicon) or a
**Processor** (Intel).

The packages have no paid signature yet, so the first start needs one extra step:

- **Mac:** open the app, close the warning, then choose **Open Anyway** in System Settings > Privacy & Security.
- **Windows:** choose **More info**, then **Run anyway**.

[backend/packaging/README.md](backend/packaging/README.md) explains how to build and test the packages.

## Local Model

Run from source, AurigaSQL can use the same Qwen model: add it in Settings, and it is downloaded once (1.3 GB). This
needs `llama-server`, which `python backend/packaging/prepare.py llama.cpp` fetches. To use your own copy, set
`AURIGASQL_LLAMA_SERVER_PATH`; see `.env.example`.

## License

AurigaSQL is licensed under the [Apache License 2.0](LICENSE).

Bundled datasets and third-party components may be subject to their own
licenses and attribution requirements.
