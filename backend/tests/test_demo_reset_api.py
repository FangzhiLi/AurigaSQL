import asyncio
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi import HTTPException

from api import handlers
from data import demo_copies
from data.models import DataSource
from data.writes import log as log_mod
from data.writes import registry
from data.writes.demo import open_demo_copy
from runtime.runtime import DbAgentRuntime, SessionState


class DemoResetApiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.orig = self.root / "orig.sqlite"
        conn = sqlite3.connect(self.orig)
        conn.executescript(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, status TEXT);"
            "INSERT INTO items VALUES (1,'a'),(2,'a');"
        )
        conn.commit()
        conn.close()
        for mod, attr, value in (
            (registry, "LOG_BASE_DIR", self.root / "logs"),
            (demo_copies, "BASE_DIR", self.root / "copies"),
        ):
            old = getattr(mod, attr)
            setattr(mod, attr, value)
            self.addCleanup(setattr, mod, attr, old)
        for cache in (registry._services, log_mod._logs):
            cache.clear()
            self.addCleanup(cache.clear)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("AURIGASQL_DEMO_WRITES", None)
        self.src = DataSource(
            id="demo:one", source_group="demo", engine="sqlite", display_name="One",
            ready=True, source_type="demo", db_path=self.orig,
        )
        self.other = DataSource(
            id="user:conn", source_group="user", engine="sqlite", display_name="Mine",
            ready=True, source_type="user_connection", db_path=self.orig,
        )
        self.tw = DataSource(
            id="tw:one", source_group="demo", engine="sqlite", display_name="TW",
            ready=True, source_type="test_write", db_path=self.orig,
        )
        self.sources = {s.id: s for s in (self.src, self.other, self.tw)}

        def resolve(source_id, user=None):
            if source_id not in self.sources:
                raise KeyError(source_id)
            return self.sources[source_id]

        for target, value in (
            ("api.handlers.resolve_data_source", resolve),
            ("api.handlers.list_data_sources", lambda **kw: [self.src, self.other]),
            ("api.handlers.list_demo_data_sources", lambda **kw: [self.src]),
        ):
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        busy = mock.patch.object(handlers.AGENT_RUNTIME, "source_busy", return_value=False)
        busy.start()
        self.addCleanup(busy.stop)

    def _apply(self):
        open_demo_copy(self.src)
        service = registry.service_for(self.src)
        rec = service.preview(task_id="t", turn=1, sql="UPDATE items SET status='x' WHERE id=1")
        service.apply(rec.id)
        return rec.id

    def _status(self):
        conn = sqlite3.connect(demo_copies.copy_path(self.src))
        try:
            return conn.execute("SELECT status FROM items WHERE id=1").fetchone()[0]
        finally:
            conn.close()

    def _reset(self, source_id):
        return asyncio.run(handlers.reset_data_source(source_id))

    def _detail(self, source_id):
        with self.assertRaises(HTTPException) as cm:
            self._reset(source_id)
        return cm.exception.status_code, cm.exception.detail

    def test_write_state_in_lists(self):
        self.assertEqual(
            asyncio.run(handlers.data_sources())["sources"][0]["write_state"],
            {"writable": True, "changes": 0, "demo_updated": False},
        )
        self.assertIsNone(asyncio.run(handlers.data_sources())["sources"][1]["write_state"])
        self._apply()
        for body in (asyncio.run(handlers.data_sources()), asyncio.run(handlers.demo_data_sources())):
            self.assertEqual(body["sources"][0]["write_state"], {"writable": True, "changes": 1, "demo_updated": False})

    def test_corrupt_log_only_nulls_that_source(self):
        second = DataSource(
            id="demo:two", source_group="demo", engine="sqlite", display_name="Two",
            ready=True, source_type="demo", db_path=self.orig,
        )
        self.sources["demo:two"] = second
        with mock.patch("api.handlers.list_data_sources", lambda **kw: [self.src, second, self.other]):
            real = handlers.demo_write_state

            def flaky(source):
                if source.id == "demo:two":
                    raise log_mod.WriteLogCorrupt("bad")
                return real(source)

            with mock.patch.object(handlers, "demo_write_state", flaky), self.assertLogs("api.handlers", "WARNING"):
                body = asyncio.run(handlers.data_sources())
        states = {s["id"]: s["write_state"] for s in body["sources"]}
        self.assertEqual(set(states), {"demo:one", "demo:two", "user:conn"})
        self.assertIsNone(states["demo:two"])
        self.assertEqual(states["demo:one"]["changes"], 0)

    def test_real_corrupt_log_file_nulls_write_state(self):
        service_path = registry.service_for(self.src).log._path
        registry._services.clear()
        log_mod._logs.clear()
        service_path.parent.mkdir(parents=True, exist_ok=True)
        service_path.write_text("{not json", encoding="utf-8")
        with self.assertLogs("api.handlers", "WARNING"):
            body = asyncio.run(handlers.data_sources())
        self.assertIsNone(body["sources"][0]["write_state"])
        self.assertEqual(len(body["sources"]), 2)

    def test_missing_original_nulls_write_state(self):
        self._apply()  # only a copy with changes compares against the original
        self.orig.unlink()
        with self.assertLogs("api.handlers", "WARNING"):
            body = asyncio.run(handlers.demo_data_sources())
        self.assertEqual(len(body["sources"]), 1)
        self.assertIsNone(body["sources"][0]["write_state"])

    def test_reset_returns_ids_and_clears_changes(self):
        wid = self._apply()
        self.assertEqual(self._status(), "x")
        body = self._reset("demo:one")
        self.assertEqual(body, {"source_id": "demo:one", "reset_write_ids": [wid]})
        self.assertEqual(self._status(), "a")
        state = asyncio.run(handlers.data_sources())["sources"][0]["write_state"]
        self.assertEqual(state["changes"], 0)

    def test_unknown_source_404(self):
        code, detail = self._detail("nope")
        self.assertEqual((code, detail), (404, "Unknown data source: nope"))

    def test_user_connection_409(self):
        self.assertEqual(self._detail("user:conn"), (409, "Data source is read-only: user:conn"))

    def test_test_write_source_409(self):
        os.environ["AURIGASQL_ENABLE_TEST_WRITES"] = "true"
        code, detail = self._detail("tw:one")
        self.assertEqual(code, 409)
        self.assertIn(detail, ("Reset is only available for demo databases: tw:one",))

    def test_switch_off_409(self):
        os.environ["AURIGASQL_DEMO_WRITES"] = "false"
        self.assertEqual(self._detail("demo:one"), (409, "Data source is read-only: demo:one"))

    def test_busy_409_and_nothing_reset(self):
        wid = self._apply()
        with mock.patch.object(handlers.AGENT_RUNTIME, "source_busy", return_value=True):
            self.assertEqual(self._detail("demo:one"), (409, "Finish or stop the chat using One first."))
        self.assertEqual(self._status(), "x")
        self.assertEqual(registry.service_for(self.src).log.active_count(), 1)
        self.assertTrue(wid)

    def test_a_stopped_chat_still_finishing_gets_its_own_409(self):
        self._apply()
        with mock.patch.object(handlers.AGENT_RUNTIME, "source_busy", return_value=True), \
                mock.patch.object(handlers.AGENT_RUNTIME, "source_stopping", return_value=True):
            self.assertEqual(
                self._detail("demo:one"), (409, "The stopped chat is still finishing; try again in a few seconds.")
            )
        self.assertEqual(self._status(), "x")

    def test_revert_recovers_missing_copy(self):
        wid = self._apply()
        demo_copies.copy_path(self.src).unlink()
        req = SimpleNamespace(source_id="demo:one", write_ids=[wid])
        with mock.patch.object(handlers, "open_demo_copy", wraps=handlers.open_demo_copy) as opened:
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(handlers.revert_writes(req))
        self.assertEqual(cm.exception.status_code, 409)
        self.assertIn("reset", str(cm.exception.detail))
        opened.assert_called_once_with(self.src)
        self.assertTrue(demo_copies.copy_path(self.src).exists())


class SourceBusyTests(unittest.TestCase):
    def _runtime(self, running, source_id="demo:one", cancelled=False):
        rt = DbAgentRuntime()
        session = SimpleNamespace(source=SimpleNamespace(id=source_id, owner_root=None))
        state = SessionState(task_id="t", data_session=session, user_query="q", model=None)
        state.running = running
        state.cancelled = cancelled
        rt._sessions["t"] = state
        return rt

    def test_a_stopped_chat_that_is_still_finishing_is_busy_and_stopping(self):
        rt = self._runtime(True, cancelled=True)
        self.assertTrue(rt.source_busy("demo:one"))
        self.assertTrue(rt.source_stopping("demo:one"))
        self.assertFalse(rt.source_stopping("demo:two"))

    def test_a_live_chat_or_a_waiting_card_is_not_stopping(self):
        self.assertFalse(self._runtime(True).source_stopping("demo:one"))
        self.assertFalse(self._runtime(False).source_stopping("demo:one"))
        rt = self._runtime(True, cancelled=True)
        rt.writes._write_waits[("demo:one", "w1")] = object()
        self.assertFalse(rt.source_stopping("demo:one"))

    def test_running_session_is_busy(self):
        rt = self._runtime(True)
        self.assertTrue(rt.source_busy("demo:one"))
        self.assertFalse(rt.source_busy("demo:two"))

    def test_idle_session_is_not_busy(self):
        self.assertFalse(self._runtime(False).source_busy("demo:one"))

    def test_pending_waits_are_busy(self):
        for attr in ("_write_waits", "_revert_waits"):
            rt = self._runtime(False)
            getattr(rt.writes, attr)[("demo:one", "w1")] = object()
            self.assertTrue(rt.source_busy("demo:one"))
            self.assertFalse(rt.source_busy("demo:two"))


if __name__ == "__main__":
    unittest.main()
