"""Two people on one server: nothing of one may reach the other.

Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import asyncio
import json
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from unittest import mock

import httpx
from dbagent.connectors.base import LLMResponse

from api import handlers
from data.connections import user as user_connections
from runtime.runtime import DbAgentRuntime
from multi_user import MultiUserServer

SOURCE = "bird:superhero"
PRIVATE_ROUTES = (
    ("POST", "/turn", {"message": "hi"}),
    ("POST", "/answer_user", {"answer": "x"}),
    ("POST", "/cancel", {}),
    ("POST", "/confirm_write", {"write_id": "W1", "decision": "apply"}),
    ("POST", "/cleanup/{task}", {}),
    ("GET", "/session/{task}", None),
    ("GET", "/events/{task}", None),
)


def sqlite_file(path, table, rows=1):
    with closing(sqlite3.connect(path)) as conn:
        conn.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
        conn.executemany(f"INSERT INTO {table} VALUES (?)", [(i,) for i in range(rows)])
        conn.commit()
    return path.read_bytes()


class ScriptedConnector:
    """Plays the model: each step is a tool call (name, args) or the final answer text."""

    provider_name = model_name = "scripted"

    def __init__(self, steps):
        self.steps = list(steps)

    def complete(self, messages, tools):
        step = self.steps.pop(0)
        if isinstance(step, str):
            return LLMResponse(step, "stop", {"role": "assistant", "content": step})
        name, args = step
        call = {"id": f"call_{len(self.steps)}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        return LLMResponse("", "tool_calls", {"role": "assistant", "content": "", "tool_calls": [call]}, tool_calls=[call])


class SeparateDataTests(MultiUserServer, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.alex, self.priya = self.client("Alex"), self.client("Priya")

    def upload(self, client, name="sales.sqlite", table="alex_sales"):
        content = sqlite_file(self.root / "upload.sqlite", table)
        (self.root / "upload.sqlite").unlink()
        return client.post("/connections/import-file", params={"engine": "sqlite", "filename": name}, content=content).json()

    def source_ids(self, client):
        return {s["id"] for s in client.get("/data-sources").json()["sources"]}

    def test_new_users_start_with_the_bird_demos_and_choose_their_own_group(self):
        self.assertIn(SOURCE, self.source_ids(self.alex))
        self.alex.post("/demo-connections", json={"source_group": "bird_interact_a"})
        self.assertNotIn(SOURCE, self.source_ids(self.alex))
        self.assertIn(SOURCE, self.source_ids(self.priya))
        self.assertFalse((self.root / "config").exists())

    def test_connections_and_uploads_belong_to_one_person(self):
        uploaded = self.upload(self.alex)
        self.assertTrue(uploaded["ok"])
        self.assertNotIn("/", uploaded["path"])
        created = self.alex.post("/connections", json={"name": "Sales", "engine": "sqlite", "path": uploaded["path"]})
        self.assertEqual(created.status_code, 200, created.text)
        connection = created.json()["connection"]
        self.assertEqual(connection["path"], uploaded["path"])
        source_id = connection["source"]["id"]
        self.assertIn(source_id, self.source_ids(self.alex))
        self.assertIn("alex_sales", self.alex.get(f"/databases/{source_id}/schema").json()["schema"])

        self.assertEqual(self.priya.get("/connections").json(), {"connections": []})
        self.assertNotIn(source_id, self.source_ids(self.priya))
        self.assertEqual(self.priya.get(f"/databases/{source_id}/schema").status_code, 404)
        self.assertEqual(self.priya.post("/freechat/start", json={"source_id": source_id, "query": "q"}).status_code, 404)
        self.assertEqual(self.priya.patch(f"/connections/{connection['id']}", json={"name": "Mine"}).status_code, 404)
        self.assertEqual(self.priya.delete(f"/connections/{connection['id']}").status_code, 404)
        # Priya can't open Alex's upload by its name either.
        stolen = self.priya.post("/connections", json={"name": "S", "engine": "sqlite", "path": uploaded["path"]})
        self.assertEqual(stolen.status_code, 400)
        # Editing without choosing a new file sends the same name back.
        renamed = self.alex.patch(f"/connections/{connection['id']}", json={"name": "Sales 2", "path": uploaded["path"]})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(self.alex.delete(f"/connections/{connection['id']}").status_code, 200)
        self.assertEqual(list(self.root.rglob("*-sales.sqlite")), [])

    def test_paths_on_the_server_are_refused(self):
        secret = self.root / "secret.sqlite"
        sqlite_file(secret, "secret")
        uploaded = self.upload(self.priya)
        mine = self.priya.post("/connections", json={"name": "Mine", "engine": "sqlite", "path": uploaded["path"]}).json()["connection"]
        for path in (str(secret), "../../../secret.sqlite", "..", f"../imported_databases/{uploaded['path']}", "~/x.sqlite", "", "file:secret.sqlite"):
            with self.subTest(path=path):
                body = {"engine": "sqlite", "path": path}
                tested = self.priya.post("/connections/test", json=body).json()
                self.assertFalse(tested["ok"])
                self.assertEqual(tested["schema_preview"], "")
                self.assertEqual(self.priya.post("/connections", json={"name": "x", **body}).status_code, 400)
                self.assertEqual(self.priya.patch(f"/connections/{mine['id']}", json={"path": path}).status_code, 400)

    def test_the_servers_own_database_sockets_are_refused(self):
        for engine in ("postgres", "mysql"):
            for host in ("/var/run/postgresql", "", " ", "@abstract", "db.example,/var/run/postgresql", "%2Fvar%2Frun%2Fpostgresql", "x?host=y"):
                body = {"engine": engine, "host": host, "database": "postgres", "username": "admin"}
                with self.subTest(engine=engine, host=host):
                    self.assertEqual(self.alex.post("/connections/test", json=body).status_code, 400)
                    self.assertEqual(self.alex.post("/connections", json={"name": "x", **body}).status_code, 400)

    def test_test_write_sources_are_not_offered(self):
        db = self.root / "shared.sqlite"
        sqlite_file(db, "shared")
        with mock.patch.dict("os.environ", {"AURIGASQL_ENABLE_TEST_WRITES": "true", "AURIGASQL_TEST_WRITE_SQLITE": str(db)}):
            self.assertNotIn("test-write:sqlite", self.source_ids(self.alex))
            body = {"source_id": "test-write:sqlite", "query": "q"}
            self.assertEqual(self.alex.post("/freechat/start", json=body).status_code, 404)

    def test_one_unreachable_database_does_not_hold_up_the_server(self):
        uploaded = self.upload(self.alex)
        self.alex.post("/connections", json={"name": "Slow", "engine": "sqlite", "path": uploaded["path"]})
        release, checking = threading.Event(), threading.Event()
        real = user_connections.validate_local_database

        def slow(engine, path):
            checking.set()
            release.wait(10)
            return real(engine, path)

        async def scenario():
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
                cookies = {"cookie": f"aurigasql_login={self.alex.cookies['aurigasql_login']}"}
                listing = asyncio.create_task(http.get("/data-sources", headers=cookies))
                await asyncio.to_thread(checking.wait, 5)
                started = time.monotonic()
                health = await http.get("/health")
                waited = time.monotonic() - started
                release.set()
                return health.status_code, waited, (await listing).status_code

        with mock.patch.object(user_connections, "validate_local_database", slow):
            status, waited, listed = asyncio.run(asyncio.wait_for(scenario(), 20))
        self.assertEqual((status, listed), (200, 200))
        self.assertLess(waited, 2)


class SeparateChatsTests(MultiUserServer, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.runtime = DbAgentRuntime()
        patcher = mock.patch.object(handlers, "AGENT_RUNTIME", self.runtime)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def person(self, name):
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver", timeout=30)
        self.addAsyncCleanup(http.aclose)
        self.assertEqual((await http.post("/auth/login", json={"name": name})).json()["status"], "ok")
        return http

    async def start(self, http, **extra):
        response = await http.post("/freechat/start", json={"source_id": SOURCE, "query": "rename hero 1", **extra})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["task_id"]

    async def run_turn(self, http, task, steps):
        with mock.patch("runtime.runtime.RegistryLiteLLMConnector", lambda *a, **k: ScriptedConnector(steps)):
            response = await http.post("/turn", json={"task_id": task, "message": "go"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def write(self, http, task, sql):
        """Ask for a write, confirm the card as this person, and return the finished turn."""
        turn = asyncio.create_task(self.run_turn(http, task, [("write_data", {"sql": sql}), "Done."]))
        for _ in range(400):
            state = (await http.get(f"/session/{task}")).json()["state"]
            if state["pending_write_id"]:
                break
            if turn.done():
                self.fail(str((await turn)["state"]["agent_events"])[-1500:])
            await asyncio.sleep(0.02)
        write_id = state["pending_write_id"]
        return turn, write_id

    async def names(self, http, task):
        reply = await self.run_turn(http, task, ["```sql\nSELECT superhero_name FROM superhero WHERE id = 1\n```"])
        return reply["state"]["_freechat_result"]

    async def changes(self, http):
        sources = (await http.get("/data-sources")).json()["sources"]
        return next(s for s in sources if s["id"] == SOURCE)["write_state"]["changes"]

    async def test_the_same_demo_database_is_separate_for_each_person(self):
        alex, priya = await self.person("Alex"), await self.person("Priya")
        chat_a, chat_p = await self.start(alex), await self.start(priya)
        original = await self.names(priya, chat_p)

        turn, write_id = await self.write(alex, chat_a, "UPDATE superhero SET superhero_name = 'Alex Man' WHERE id = 1")
        approval = {"task_id": chat_a, "write_id": write_id, "decision": "apply"}
        self.assertEqual((await priya.post("/confirm_write", json=approval)).status_code, 404)
        # Alex's open card doesn't make the database busy for Priya.
        self.assertEqual((await priya.post(f"/data-sources/{SOURCE}/reset")).status_code, 200)
        self.assertEqual((await alex.post(f"/data-sources/{SOURCE}/reset")).status_code, 409)
        self.assertEqual((await alex.post("/confirm_write", json=approval)).status_code, 200)
        await turn
        self.assertIn("Alex Man", await self.names(alex, chat_a))
        self.assertEqual(await self.names(priya, chat_p), original)
        self.assertEqual((await self.changes(alex), await self.changes(priya)), (1, 0))

        # The same row, changed by both, with the same write number: no conflict and no mix-up.
        turn, write_p = await self.write(priya, chat_p, "UPDATE superhero SET superhero_name = 'Priya Woman' WHERE id = 1")
        self.assertEqual(write_p, write_id)
        body = {"task_id": chat_p, "write_id": write_p, "decision": "apply"}
        self.assertEqual((await priya.post("/confirm_write", json=body)).status_code, 200)
        await turn
        writes = {"params": {"task_id": chat_a, "source_id": SOURCE}}
        self.assertEqual(len((await alex.get("/writes", **writes)).json()["writes"]), 1)
        self.assertEqual((await priya.get("/writes", **writes)).json()["writes"], [])

        plan = (await alex.post("/revert", json={"source_id": SOURCE, "write_ids": [write_id]})).json()
        confirm = {"source_id": SOURCE, "revert_id": plan["revert_id"], "decision": "revert"}
        self.assertEqual((await priya.post("/confirm_revert", json=confirm)).status_code, 404)
        self.assertEqual((await alex.post("/confirm_revert", json=confirm)).status_code, 200)
        self.assertEqual(await self.names(alex, chat_a), original)
        self.assertIn("Priya Woman", await self.names(priya, chat_p))
        self.assertEqual((await alex.post(f"/data-sources/{SOURCE}/reset")).status_code, 200)
        self.assertEqual(await self.changes(priya), 1)
        # Nothing landed in the folders a single-user install uses.
        for shared in ("demo_copies", "write_logs", "logs", "config"):
            self.assertFalse((self.root / shared).exists(), shared)

    async def test_another_persons_chat_looks_unknown(self):
        alex, priya = await self.person("Alex"), await self.person("Priya")
        task = await self.start(alex)

        async def ask(method, path, body, task_id):
            path = path.format(task=task_id)
            response = await priya.request(method, path, json=None if body is None else {"task_id": task_id, **body})
            return response.status_code, response.text.replace(task_id, "TASK")

        for method, path, body in PRIVATE_ROUTES:
            with self.subTest(path=path):
                self.assertEqual(await ask(method, path, body, task), await ask(method, path, body, "missing"))
        self.assertTrue(self.runtime.has_session(task))
        self.assertFalse(self.runtime._sessions[task].cancelled)

    async def test_taking_another_persons_chat_id_starts_a_separate_chat(self):
        alex, priya = await self.person("Alex"), await self.person("Priya")
        wanted = "0b8b9a52-3c3f-4a3e-9d0e-6d8f0a1b2c3d"
        self.assertEqual(await self.start(alex, task_id=wanted), wanted)
        self.assertNotEqual(await self.start(priya, task_id=wanted), wanted)
        repeat = await alex.post("/freechat/start", json={"source_id": SOURCE, "query": "q", "task_id": wanted})
        self.assertEqual(repeat.status_code, 409)

    async def test_the_agent_cannot_open_another_persons_database(self):
        alex, priya = await self.person("Alex"), await self.person("Priya")
        chat_a, chat_p = await self.start(alex), await self.start(priya)
        turn, write_id = await self.write(alex, chat_a, "UPDATE superhero SET superhero_name = 'Secret' WHERE id = 1")
        await alex.post("/confirm_write", json={"task_id": chat_a, "write_id": write_id, "decision": "apply"})
        await turn
        theirs = str(self.runtime._sessions[chat_a].data_session.run_config.db_path)
        reply = await self.run_turn(priya, chat_p, [
            ("run_sqlite_readonly", {"db_path": theirs, "sql": "SELECT superhero_name FROM superhero WHERE id = 1"}), "Done.",
        ])
        tool = next(item for item in reply["state"]["tool_trajectory"] if item.get("role") == "tool")
        self.assertNotIn("Secret", tool["content"])
        self.assertNotIn("Error", tool["content"])


if __name__ == "__main__":
    unittest.main()
