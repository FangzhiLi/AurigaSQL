"""Chats saved on a shared server, and server paths kept out of everything it sends.

Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import os
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException
from fastapi.testclient import TestClient

from api import handlers, redact
from api.app import create_app
from api.routers import workspace
from runtime.runtime import DbAgentRuntime
from shared import config
from multi_user import MultiUserServer
from test_user_isolation import SOURCE, ScriptedConnector


class SavedChatsTests(MultiUserServer, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.alex, self.priya = self.client("Alex"), self.client("Priya")

    def test_chats_follow_the_person_to_another_computer(self):
        first, second = {"id": "a", "title": "Café   \"q\""}, {"id": "b", "rawEvents": []}
        for chat in (first, second, {**first, "title": "Renamed"}):
            self.assertEqual(self.alex.put(f"/workspace/chats/{chat['id']}", json=chat).status_code, 200)
        self.assertEqual(self.alex.put("/workspace/state/app", json={"sidebar_width": 300}).status_code, 200)
        for canvas in ("one", "two"):
            self.assertEqual(self.alex.put(f"/workspace/layouts/{canvas}", json={"expanded": [canvas]}).status_code, 200)
        self.assertEqual(self.alex.delete("/workspace/layouts/one").status_code, 200)
        expected = {"chats": [{**first, "title": "Renamed"}, second], "layouts": {"two": {"expanded": ["two"]}}, "state": {"app": {"sidebar_width": 300}}}
        self.assertEqual(self.client("alex").get("/workspace").json(), expected)
        self.assertEqual(self.priya.get("/workspace").json(), {"chats": [], "layouts": {}, "state": {}})

        # Priya's chat with the same id is another chat.
        self.priya.put("/workspace/chats/a", json={"id": "a", "title": "Hers"})
        self.priya.delete("/workspace/chats/b")
        self.priya.delete("/workspace/layouts/two")
        self.assertEqual(self.alex.get("/workspace").json(), expected)
        self.alex.delete("/workspace/chats/a")
        self.assertEqual(self.alex.get("/workspace").json()["chats"], [second])

    def test_bad_saves_are_refused(self):
        for content in (b"", b"[1]", b"not json", b'{"a":', b"\xff", b"[" * 100_000):
            with self.subTest(content=content[:10]):
                self.assertEqual(self.alex.put("/workspace/chats/a", content=content).status_code, 400)
        self.assertEqual(self.alex.put("/workspace/state/other", json={}).status_code, 422)
        with mock.patch.object(workspace, "MAX_ITEM_BYTES", 10):
            self.assertEqual(self.alex.put("/workspace/chats/a", json={"title": "x" * 20}).status_code, 413)
        self.assertEqual(self.alex.get("/workspace").json()["chats"], [])

    def test_a_single_user_install_keeps_chats_in_the_browser(self):
        with mock.patch.dict(os.environ, {"AURIGASQL_MULTI_USER": ""}):
            self.assertEqual(TestClient(create_app()).get("/workspace").status_code, 409)


class NoServerPathsTests(MultiUserServer, unittest.TestCase):
    def assertClean(self, text):
        for root in (str(self.root), str(config.DATASETS_ROOT), str(config.REPO_ROOT), "aurigasql-temporary"):
            self.assertNotIn(root, text)

    def test_a_whole_chat_shows_no_server_path(self):
        runtime = DbAgentRuntime()
        steps = [
            ("run_sqlite_readonly", {"db_path": f"{self.root}/users/x/demo_copies/y.sqlite", "sql": "SELECT nope"}),
            f"I opened {self.root}/users/x/demo_copies/y.sqlite.\n```sql\nSELECT 1 AS one\n```",
        ]
        with mock.patch.object(handlers, "AGENT_RUNTIME", runtime), TestClient(self.app) as alex:
            alex.post("/auth/login", json={"name": "Alex"})
            started = alex.post("/freechat/start", json={"source_id": SOURCE, "query": "q"})
            task = started.json()["task_id"]
            with mock.patch("runtime.runtime.RegistryLiteLLMConnector", lambda *a, **k: ScriptedConnector(steps)):
                turn = alex.post("/turn", json={"task_id": task, "message": "go"})
            self.assertIn("db_path", turn.text)
            self.assertIn("y.sqlite", turn.text)  # the name stays, the folder goes
            for response in (started, turn, alex.get(f"/session/{task}"), alex.get("/data-sources"), alex.get("/data-sources/demo")):
                self.assertEqual(response.status_code, 200)
                self.assertClean(response.text)
            with alex.websocket_connect("/ws") as ws:
                ws.send_json({"op": "subscribe", "task_id": task, "after": -1})
                events = [ws.receive_text() for _ in range(len(turn.json()["state"]["agent_events"]))]
            self.assertIn("SELECT nope", "".join(events))
            self.assertClean("".join(events))

    def test_errors_show_no_server_path(self):
        async def fail(*_):
            raise HTTPException(500, f"cannot open '{self.root}/users/x/a.sqlite', sorry")

        with mock.patch.object(handlers.AGENT_RUNTIME, "owned_by", return_value=True), \
                mock.patch.object(handlers.AGENT_RUNTIME, "answer_user", fail):
            reply = self.client("Alex").post("/answer_user", json={"task_id": "t", "answer": "x"})
        self.assertEqual(reply.json(), {"detail": "cannot open 'a.sqlite', sorry"})

    @unittest.skipIf(os.name == "nt", "a Linux path")
    def test_a_short_install_path_is_matched_as_a_whole(self):
        roots = {name: Path("/data") for name in ("RUNTIME_ROOT", "DATASETS_ROOT", "RESOURCE_ROOT", "REPO_ROOT")}
        with mock.patch.multiple(config, **roots):
            for text in ("sales/data/2024.csv", "/data-old/a.csv", "/database/a", "https://host.example/data/a", "my/data", "/data.csv"):
                with self.subTest(kept=text):
                    self.assertEqual(redact.hide_server_paths(text), text)
            for text, shown in (
                ("in /data/users/x/a.db.", "in a.db."), ("line\\n/data/x/a.db", "line\\na.db"), ("file:///data/x/a.db", "file://a.db"),
                ("\\u4e2d/data/x/a.db", "\\u4e2da.db"), ("\u4e2d/data/x/a.db", "\u4e2da.db"), ('"/data"', '"data"'),
            ):
                with self.subTest(hidden=text):
                    self.assertEqual(redact.hide_server_paths(text), shown)

    def test_other_text_is_left_alone(self):
        text = '{"path": "/home/someone/data.csv", "tmp": "/tmp/report.csv", "sql": "a/b"}'
        self.assertEqual(redact.hide_server_paths(text), text)
        with mock.patch.dict(os.environ, {"AURIGASQL_MULTI_USER": ""}):
            own = f'{{"path": "{self.root}/a.sqlite"}}'
            self.assertEqual(redact.hide_server_paths(own), own)


if __name__ == "__main__":
    unittest.main()
