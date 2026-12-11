"""Test the packed app's own files: the backend, the sign-in page and the model, with no internet needed.

    python backend/packaging/smoke_test.py frontend/release/linux-arm64-unpacked/resources

On a Mac the folder is .../AurigaSQL.app/Contents/Resources. It runs the backend the way
frontend/electron/backend.cjs does, in a temporary data folder.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

EXE = ".exe" if sys.platform == "win32" else ""
QUESTION = ("bird:superhero", "How many superheroes are associated with each publisher?")


class Browser:
    """One person: their own cookies, at one address."""

    def __init__(self, base: str) -> None:
        self.base = base
        self._open = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        ).open

    def ask(self, method: str, path: str, body: Any = None, *, timeout: float = 30, headers: dict | None = None) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data, {"Content-Type": "application/json", **(headers or {})}, method=method)
        try:
            with self._open(request, timeout=timeout) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, raw.decode("utf-8", "replace")

    def get(self, path: str, **options: Any) -> Any:
        status, answer = self.ask("GET", path, **options)
        check(status == 200, f"GET {path}: {status} {str(answer)[:300]}")
        return answer

    def post(self, path: str, body: Any = None, **options: Any) -> Any:
        status, answer = self.ask("POST", path, body or {}, **options)
        check(status == 200, f"POST {path}: {status} {str(answer)[:300]}")
        return answer


def check(passed: bool, problem: str) -> None:
    if not passed:
        raise AssertionError(problem)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Backend:
    def __init__(self, resources: Path, data: Path, **extra: str) -> None:
        self.instance, self.data = uuid.uuid4().hex, data
        (data / "backend.log").write_bytes(b"")
        port = free_port()
        clean = {name: value for name, value in os.environ.items() if not name.upper().startswith("AURIGASQL_")}
        self.process = subprocess.Popen(
            [str(resources / "backend" / f"aurigasql-bff{EXE}")], cwd=data, stdin=subprocess.PIPE,
            stdout=open(data / "backend.log", "ab"), stderr=subprocess.STDOUT,
            env={
                **clean,
                "AURIGASQL_DESKTOP": "1",
                "AURIGASQL_MULTI_USER": "true",
                "AURIGASQL_STOP_WITH_STDIN": "1",
                "AURIGASQL_INSTANCE_ID": self.instance,
                "AURIGASQL_BFF_PORT": str(port),
                "AURIGASQL_RESOURCES_DIR": str(resources),
                "AURIGASQL_DATASETS_DIR": str(resources / "datasets"),
                "AURIGASQL_FRONTEND_DIR": str(resources / "frontend"),
                "AURIGASQL_LLAMA_SERVER_PATH": str(resources / "llama.cpp" / f"llama-server{EXE}"),
                "AURIGASQL_LOCAL_MODEL_PATH": str(next((resources / "models").glob("*.gguf"))),
                "AURIGASQL_USER_DATA_DIR": str(data),
                "PYTHONUTF8": "1",
                **extra,
            },
        )
        self.base = f"http://127.0.0.1:{port}"
        self.started = time.monotonic()
        self._wait(lambda: self._health() == self.instance, 120, "answer")

    def _health(self) -> str:
        try:
            return Browser(self.base).ask("GET", "/health", timeout=2)[1]["instance"]
        except (OSError, TypeError, KeyError):
            return ""

    def _wait(self, done: Any, seconds: float, what: str) -> None:
        deadline = time.monotonic() + seconds
        while not done():
            check(self.process.poll() is None, f"the backend ended with code {self.process.returncode}")
            check(time.monotonic() < deadline, f"the backend did not {what} in {seconds:.0f} seconds")
            time.sleep(0.2)

    def wait_for_model(self, browser: Browser) -> int:
        def ready() -> bool:
            check("The local model is not running" not in self.log(), "the model server didn't start")
            return browser.get("/local-model/status")["running"]

        self._wait(ready, 360, "load the model")
        return json.loads((self.data / "local-model.pid").read_text())["pid"]

    def log(self) -> str:
        return (self.data / "backend.log").read_text(encoding="utf-8", errors="replace")

    def close_stdin(self) -> None:
        self.process.stdin.close()
        self.process.wait(timeout=12)


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        listing = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
        return f" {pid} " in listing
    state = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def gone(pid: int, seconds: float = 8) -> bool:
    deadline = time.monotonic() + seconds
    while alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.2)
    return True


def check_page(base: str) -> None:
    page = Browser(base).get("/")
    check('name="aurigasql-server" content="desktop"' in page, "the page doesn't know it is the desktop app")
    script = page.split('src="./', 1)[1].split('"', 1)[0]
    check(len(Browser(base).get(f"/{script}")) > 100_000, "the page's script is missing")
    status, _ = Browser(base).ask("GET", "/data-sources")
    check(status == 401, f"data without signing in gave {status}")
    status, _ = Browser(base).ask("GET", "/health", headers={"Host": "evil.example"})
    check(status == 400, f"another host name gave {status}")
    status, _ = Browser(base).ask("POST", "/auth/login", {"name": "x"}, headers={"Origin": "https://evil.example"})
    check(status == 403, f"another website signing in gave {status}")


def sign_in(base: str, name: str) -> Browser:
    person = Browser(base)
    check(person.post("/auth/login", {"name": name})["status"] == "ok", f"{name} couldn't sign in")
    check(person.get("/auth/me")["user"]["name"] == name, "signed in as someone else")
    return person


def check_people_apart(anna: Browser, ben: Browser) -> None:
    for group in ("bird", "bird_interact_a"):  # one set at a time
        anna.post("/demo-connections", {"source_group": group})
        sources = anna.get("/data-sources")["sources"]
        check(len(sources) == 6 and all(source["ready"] for source in sources), f"demo databases: {sources}")
    # A new person starts with the first set, and Anna's switch to the second one is hers alone.
    check({source["source_group"] for source in ben.get("/data-sources")["sources"]} == {"bird"}, "Ben got Anna's databases")
    schema = ben.get("/databases/Formula%201/schema")
    check(bool(str(schema.get("schema") or "").strip()), "the Formula 1 schema is empty")

    saved = anna.post("/llm/configs", {
        "label": "Anna's model", "provider": "openai", "model": "openai/gpt-test", "api_key": "not-a-key", "api_base": "",
    })
    check("not-a-key" not in json.dumps(saved), "a saved key was sent back")
    check("Anna's model" in json.dumps(anna.get("/models")), "Anna's saved model is missing")
    check("Anna's model" not in json.dumps(ben.get("/models")), "Ben sees Anna's model")
    for person in (anna, ben):
        models = person.get("/models")
        local = next((m for m in models["models"] if "Qwen3.5" in m["label"]), None)
        check(bool(local and local["available"]), f"the bundled model isn't offered: {models}")


def ask_question(person: Browser) -> str:
    """A question to the bundled model, as the page asks it. The model is small and may need more than one try."""
    source, question = QUESTION
    for attempt in range(1, 4):
        started = time.monotonic()
        task = person.post("/freechat/start", {"source_id": source, "query": question, "model": ""})["task_id"]
        turn = person.post("/turn", {"task_id": task, "message": question, "model": ""}, timeout=900)
        answer = next((e for e in reversed(turn["agent_events"]) if e.get("type") == "final_answer"), {})
        if answer.get("sql") and answer.get("result"):
            return f"{time.monotonic() - started:.0f}s (try {attempt}): {' '.join(answer['sql'].split())}"
    raise AssertionError(f"no answer from the bundled model: {json.dumps(turn)[-1500:]}")


def run(resources: Path) -> None:
    # A folder name with a space and other letters, as a person's own may have.
    with tempfile.TemporaryDirectory(prefix="aurigasql smoke é中 ", ignore_cleanup_errors=True) as folder:
        data = Path(folder)
        first = second = None
        try:
            first = Backend(resources, data)
            print(f"backend answers after {time.monotonic() - first.started:.1f}s", flush=True)
            check_page(first.base)
            print("sign-in page and protection: ok", flush=True)
            anna, ben = sign_in(first.base, "Anna"), sign_in(first.base, "Ben")
            check_people_apart(anna, ben)
            print("two people, demo databases, saved models: ok", flush=True)
            model = first.wait_for_model(anna)
            print(f"model ready after {time.monotonic() - first.started:.0f}s", flush=True)
            print(f"question answered by the bundled model in {ask_question(ben)}", flush=True)
            first.close_stdin()
            check(gone(model), "the model server outlived the app")
            print("quit: nothing left running", flush=True)

            # Killed outright, the backend can't stop the model server; the next start must.
            second = Backend(resources, data, AURIGASQL_LOCAL_MODEL_PORT=str(free_port()))
            left = second.wait_for_model(anna_again := sign_in_again(second.base, "Anna"))
            check(
                {source["source_group"] for source in anna_again.get("/data-sources")["sources"]} == {"bird_interact_a"},
                "Anna's choice of databases is gone after a restart",
            )
            second.process.kill()
            second.process.wait(timeout=10)
            second = Backend(resources, data)
            check(second.wait_for_model(sign_in_again(second.base, "Anna")) != left, "the old model server was not replaced")
            check(gone(left), "a model server from a killed run is still there")
            print("killed and started again: ok", flush=True)
        except BaseException:
            for name in ("backend.log", "logs/local-model.log"):
                if (log := data / name).is_file():
                    print(f"--- {name}\n{log.read_text(encoding='utf-8', errors='replace')[-4000:]}", file=sys.stderr)
            raise
        finally:
            for backend in (first, second):
                if backend and backend.process.poll() is None:
                    try:
                        backend.close_stdin()
                    except subprocess.TimeoutExpired:
                        backend.process.kill()


def sign_in_again(base: str, name: str) -> Browser:
    person = Browser(base)
    check(person.post("/auth/login", {"name": name})["status"] == "exists", f"{name} was forgotten")
    check(person.post("/auth/login", {"name": name, "existing_ok": True})["status"] == "ok", f"{name} can't come back")
    return person


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("resources", type=Path)
    resources = parser.parse_args().resources.resolve()
    check((resources / "backend").is_dir(), f"no packed app at {resources}")
    sys.stdout.reconfigure(encoding="utf-8")
    run(resources)
    print("All checks passed.")


if __name__ == "__main__":
    main()
