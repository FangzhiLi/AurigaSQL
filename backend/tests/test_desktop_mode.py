"""The installed app: the same sign-in as a shared server, on the person's own computer."""
import http.server
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from multi_user import MultiUserServer
from shared import filelock, llm_profile_store, local_model
from shared.llm_compat import friendly_llm_error

FAKE_SERVER = '''#!{python}
import http.server, json, os, sys
args = sys.argv[1:]
open(os.environ["FAKE_LOG"], "a").write(json.dumps(args) + "\\n")
if os.environ.get("FAKE_NO_GPU") and "--device" not in args:
    sys.exit(1)
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.headers.get("Authorization") == "Bearer " + os.environ["LLAMA_API_KEY"]
        self.send_response(200 if ok else 401); self.end_headers()
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", int(args[args.index("--port") + 1])), Handler).serve_forever()
'''


class DesktopServerTests(MultiUserServer, unittest.TestCase):
    def setUp(self):
        desktop = mock.patch.dict(os.environ, {})
        desktop.start()
        self.addCleanup(desktop.stop)
        super().setUp()
        os.environ["AURIGASQL_DESKTOP"] = "1"
        os.environ["AURIGASQL_ADMIN_CODE"] = ""
        from api.app import create_app

        (self.root / "web").mkdir()
        (self.root / "web" / "index.html").write_text("<html><head></head></html>")
        os.environ["AURIGASQL_FRONTEND_DIR"] = str(self.root / "web")
        self.app = create_app()

    def anonymous(self):
        client = super().anonymous()
        client.base_url = "http://127.0.0.1:6013"
        return client

    def test_the_page_knows_it_is_the_desktop_app_and_asks_for_a_name(self):
        client = self.anonymous()
        self.assertIn('content="desktop"', client.get("/").text)
        me = client.get("/auth/me").json()
        self.assertTrue(me["multi_user"])
        self.assertFalse(me["admin_available"])
        self.assertEqual(client.get("/models").status_code, 401)
        self.assertEqual(self.client("Ann").get("/models").status_code, 200)

    def test_another_name_for_this_computer_is_refused(self):
        self.assertEqual(self.anonymous().get("/health", headers={"host": "evil.example"}).status_code, 400)
        self.assertEqual(self.anonymous().get("/health", headers={"host": "127.0.0.1:6013"}).status_code, 200)

    def test_health_says_which_run_this_is(self):
        with mock.patch.dict(os.environ, {"AURIGASQL_INSTANCE_ID": "abc"}):
            self.assertEqual(self.anonymous().get("/health").json()["instance"], "abc")

    def test_a_model_error_does_not_mention_an_admin(self):
        text = friendly_llm_error(RuntimeError("boom"), provider="other", model="openai/x", api_base="http://127.0.0.1:1/v1", shared=True)
        self.assertNotIn("admin", text)


@unittest.skipIf(sys.platform == "win32", "the fake server is a script")
class LocalModelTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        server = self.root / "llama-server"
        server.write_text(FAKE_SERVER.format(python=sys.executable))
        server.chmod(server.stat().st_mode | stat.S_IXUSR)
        model = self.root / "model.gguf"
        model.write_bytes(b"gguf")
        self.log = self.root / "log"
        config = self.root / "config"
        config.mkdir()
        for patcher in (
            mock.patch.dict(os.environ, {
                "AURIGASQL_DESKTOP": "1", "AURIGASQL_LLAMA_SERVER_PATH": str(server),
                "AURIGASQL_LOCAL_MODEL_PATH": str(model), "FAKE_LOG": str(self.log),
            }),
            mock.patch.object(local_model, "RUNTIME_ROOT", self.root),
            mock.patch.object(local_model, "_port", 0),
            mock.patch.object(local_model, "_gpu_works", True),
            mock.patch.object(llm_profile_store, "CONFIG_DIR", config),
            mock.patch.object(llm_profile_store, "PROFILE_PATH", config / "llm_profiles.json"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(local_model.stop)

    def launches(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_it_starts_once_and_stops(self):
        local_model.start()
        local_model.start()
        self.assertTrue(local_model.running())
        self.assertEqual(len(self.launches()), 1)
        local_model.stop()
        self.assertFalse(local_model.running())
        self.assertFalse((self.root / "local-model.pid").exists())

    def test_it_falls_back_to_the_processor(self):
        with mock.patch.dict(os.environ, {"FAKE_NO_GPU": "1"}):
            local_model.start()
            self.assertTrue(local_model.running())
        self.assertEqual(["--device" in args for args in self.launches()], [False, True])

    def test_another_program_on_the_port_is_not_mistaken_for_it(self):
        class Anyone(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        other = http.server.HTTPServer(("127.0.0.1", 0), Anyone)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        with mock.patch.object(local_model, "PREFERRED_PORT", other.server_address[1]):
            local_model.start()
        self.assertNotIn(str(other.server_address[1]), self.launches()[0])

    def test_a_server_left_by_a_killed_run_is_stopped(self):
        local_model.start()
        left = local_model._process
        with mock.patch.object(local_model, "_process", None), mock.patch.object(local_model, "_port", 0):
            local_model._api_base()
            self.assertIsNotNone(left.wait(timeout=5))

    def test_everyone_gets_it_as_the_default_and_a_new_run_updates_it(self):
        with mock.patch.object(local_model, "start"):
            local_model.prepare()
            first = llm_profile_store.load_profile_file()
            with mock.patch.object(local_model, "_key", "next-run"):
                local_model.prepare()
        second = llm_profile_store.load_profile_file()
        self.assertEqual(len(second.profiles), 1)
        self.assertEqual(second.default_model_id, first.profiles[0].id)
        self.assertEqual(second.profiles[0].api_key, "next-run")


class FileLockTests(unittest.TestCase):
    def test_the_second_one_waits(self):
        with tempfile.TemporaryDirectory() as folder:
            path, order = Path(folder) / "lock", []

            def second():
                with filelock.locked(path):
                    order.append("second")

            with filelock.locked(path):
                thread = threading.Thread(target=second)
                thread.start()
                time.sleep(0.2)
                order.append("first")
            thread.join(timeout=5)
        self.assertEqual(order, ["first", "second"])


if __name__ == "__main__":
    unittest.main()
