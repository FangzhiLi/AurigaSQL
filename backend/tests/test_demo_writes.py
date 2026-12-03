import hashlib
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from data import demo_copies
from data.models import DataSource
from data.writes import log as log_mod
from data.writes import registry
from data.writes.adapters import SqliteWriteAdapter, adapter_for
from data.writes.service import source_lock
from data.writes.demo import demo_write_state, open_demo_copy, reset_demo_source
from data.engines.session import create_data_session, execute_final_sql
from data.sources_test_write import is_writable


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class DemoWritesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.orig = self.root / "orig.sqlite"
        self._make_original("a")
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
        logs = mock.patch("data.engines.sqlite.LOGS_DIR", self.root / "session_logs")
        logs.start()
        self.addCleanup(logs.stop)
        self.src = DataSource(
            id="demo:one", source_group="demo", engine="sqlite", display_name="One",
            ready=True, source_type="demo", db_path=self.orig,
        )

    def _make_original(self, status):
        self.orig.unlink(missing_ok=True)
        conn = sqlite3.connect(self.orig)
        conn.executescript(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, status TEXT);"
            f"INSERT INTO items VALUES (1,'{status}'),(2,'{status}');"
        )
        conn.commit()
        conn.close()

    def _status(self, path, row=1):
        conn = sqlite3.connect(path)
        try:
            return conn.execute("SELECT status FROM items WHERE id=?", (row,)).fetchone()[0]
        finally:
            conn.close()

    def _apply(self, sql="UPDATE items SET status='x' WHERE id=1"):
        service = registry.service_for(self.src)
        rec = service.preview(task_id="t", turn=1, sql=sql)
        return service, service.apply(rec.id)

    def test_open_creates_copy_without_touching_log(self):
        state = open_demo_copy(self.src)
        self.assertTrue(state.created)
        self.assertTrue(state.path.exists())
        self.assertEqual(registry.service_for(self.src).log.active_count(), 0)

    def test_writes_go_to_the_copy_and_original_is_untouched(self):
        before = sha(self.orig)
        open_demo_copy(self.src)
        self._apply()
        self.assertEqual(self._status(demo_copies.copy_path(self.src)), "x")
        self.assertEqual(self._status(self.orig), "a")
        self.assertEqual(sha(self.orig), before)

    def test_deleted_copy_marks_writes_reset(self):
        open_demo_copy(self.src)
        service, rec = self._apply()
        demo_copies.copy_path(self.src).unlink()
        state = open_demo_copy(self.src)
        self.assertTrue(state.recreated)
        self.assertEqual(service.log.get(rec.id).status, "reset")
        self.assertEqual(self._status(state.path), "a")
        with self.assertRaisesRegex(ValueError, "cannot be reverted: the database was reset to the original"):
            service.plan_revert([rec.id])

    def test_updated_original_replaces_clean_copy(self):
        open_demo_copy(self.src)
        self._make_original("b")
        self.assertFalse(demo_write_state(self.src)["demo_updated"])  # clean copy: no hint, it refreshes silently
        state = open_demo_copy(self.src)
        self.assertFalse(state.original_changed)
        self.assertEqual(sha(state.path), sha(self.orig))
        self.assertFalse(demo_write_state(self.src)["demo_updated"])

    def test_updated_original_keeps_dirty_copy(self):
        open_demo_copy(self.src)
        self._apply()
        self._make_original("b")
        state = open_demo_copy(self.src)
        self.assertTrue(state.original_changed)
        self.assertEqual(self._status(state.path), "x")
        self.assertTrue(demo_write_state(self.src)["demo_updated"])

    def test_reset_restores_rows_and_marks_reset(self):
        open_demo_copy(self.src)
        _, rec = self._apply()
        self.assertEqual(demo_write_state(self.src)["changes"], 1)
        self.assertEqual(reset_demo_source(self.src), [rec.id])
        self.assertEqual(self._status(demo_copies.copy_path(self.src)), "a")
        self.assertEqual(demo_write_state(self.src)["changes"], 0)
        self.assertEqual(registry.service_for(self.src).log.next_write_id(), "W2")

    def test_write_state_none_when_switch_off_and_for_user_connections(self):
        self.assertEqual(demo_write_state(self.src), {"writable": True, "changes": 0, "demo_updated": False})
        os.environ["AURIGASQL_DEMO_WRITES"] = "false"
        self.assertIsNone(demo_write_state(self.src))
        os.environ.pop("AURIGASQL_DEMO_WRITES")
        user = DataSource(
            id="user:x", source_group="mine", engine="sqlite", display_name="X",
            ready=True, source_type="user_connection", db_path=self.orig,
        )
        self.assertIsNone(demo_write_state(user))

    def test_write_state_for_test_write_source(self):
        src = DataSource(
            id="test-write:sqlite", source_group="test_write", engine="sqlite", display_name="T",
            ready=True, source_type="test_write", db_path=self.orig,
        )
        self.assertIsNone(demo_write_state(src))
        os.environ["AURIGASQL_ENABLE_TEST_WRITES"] = "true"
        self.assertEqual(demo_write_state(src), {"writable": True, "changes": 0, "demo_updated": False})

    def test_write_state_does_not_create_copy(self):
        demo_write_state(self.src)
        self.assertFalse(demo_copies.copy_path(self.src).exists())
        self.assertFalse((self.root / "copies").exists())

    def test_open_demo_copy_waits_for_the_source_lock(self):
        open_demo_copy(self.src)
        self._make_original("b")  # clean copy + changed original: open would overwrite
        done = threading.Event()
        lock = source_lock(self.src.id)
        lock.acquire()
        try:
            t = threading.Thread(target=lambda: (open_demo_copy(self.src), done.set()))
            t.start()
            self.assertFalse(done.wait(0.3))
            self.assertNotEqual(sha(demo_copies.copy_path(self.src)), sha(self.orig))
        finally:
            lock.release()
        t.join(5)
        self.assertTrue(done.is_set())
        self.assertEqual(sha(demo_copies.copy_path(self.src)), sha(self.orig))

    def test_adapter_for_demo_source_points_at_the_copy(self):
        adapter = adapter_for(self.src)
        self.assertIsInstance(adapter, SqliteWriteAdapter)
        self.assertEqual(adapter.db_path, str(demo_copies.copy_path(self.src)))

    def test_adapter_for_demo_source_with_switch_off_is_not_the_copy(self):
        os.environ["AURIGASQL_DEMO_WRITES"] = "false"
        adapter = adapter_for(self.src)
        self.assertEqual(adapter.db_path, str(self.orig))
        self.assertNotEqual(adapter.db_path, str(demo_copies.copy_path(self.src)))

    def test_is_writable_covers_demo_sources(self):
        self.assertTrue(is_writable(self.src))
        os.environ["AURIGASQL_DEMO_WRITES"] = "false"
        self.assertFalse(is_writable(self.src))

    def test_writable_demo_session_reads_the_copy(self):
        s = create_data_session(self.src, "t1")
        self.assertTrue(s.writable)
        self.assertEqual(Path(s.run_config.db_path), demo_copies.copy_path(self.src))
        self.assertEqual(s.cleanup_paths, [])
        self.assertIn("This database is writable.", s.run_config.prompt_prefix)
        self.assertNotIn("test database", s.run_config.prompt_prefix)
        self.assertIn(f"SQLite database path: {demo_copies.copy_path(self.src)}", s.run_config.prompt_prefix)

    def test_second_chat_sees_first_chats_write(self):
        a = create_data_session(self.src, "a")
        self._apply()
        b = create_data_session(self.src, "b")
        self.assertIn("x", execute_final_sql(b, "SELECT status FROM items WHERE id=1"))
        self.assertIn("x", execute_final_sql(a, "SELECT status FROM items WHERE id=1"))

    def test_open_session_reads_original_after_reset(self):
        a = create_data_session(self.src, "a")
        self._apply()
        reset_demo_source(self.src)
        out = execute_final_sql(a, "SELECT status FROM items WHERE id=1")
        self.assertNotIn("Error", out)
        self.assertIn("a", out)
        self.assertNotIn("x", out)

    def test_revert_after_restart_uses_copy(self):
        create_data_session(self.src, "a")
        before = sha(self.orig)
        service, rec = self._apply()
        registry._services.clear()
        log_mod._logs.clear()
        service = registry.service_for(self.src)
        plan = service.plan_revert([rec.id])
        self.assertEqual(plan.status, "ok")
        service.execute_revert(plan.id)
        self.assertEqual(self._status(demo_copies.copy_path(self.src)), "a")
        self.assertEqual(sha(self.orig), before)

    def test_switch_off_demo_session_is_read_only_copy_per_session(self):
        os.environ["AURIGASQL_DEMO_WRITES"] = "false"
        s = create_data_session(self.src, "t1")
        self.assertFalse(s.writable)
        self.assertNotEqual(Path(s.run_config.db_path), demo_copies.copy_path(self.src))
        self.assertEqual(Path(s.run_config.db_path).parent, s.workspace_dir)
        self.assertEqual(s.cleanup_paths, [Path(s.run_config.db_path)])
        self.assertFalse((self.root / "copies").exists())
        self.assertNotIn("writable", s.run_config.prompt_prefix)
        from data.engines import sqlite as eng
        eng.cleanup(s)

    def test_temporary_demo_session_is_not_writable(self):
        s = create_data_session(self.src, "t1", temporary=True)
        self.addCleanup(s.temporary_workspace.cleanup)
        self.assertFalse(s.writable)
        self.assertNotEqual(Path(s.run_config.db_path), demo_copies.copy_path(self.src))
        self.assertFalse((self.root / "copies").exists())

    def test_original_never_changes_through_full_flow(self):
        before = sha(self.orig)
        create_data_session(self.src, "a")
        service, rec = self._apply()
        service.plan_revert([rec.id])
        reset_demo_source(self.src)
        self.assertEqual(sha(self.orig), before)

    def test_temporary_session_reads_users_copy_and_stays_read_only(self):
        open_demo_copy(self.src)
        self._apply()
        before = sha(self.orig)
        s = create_data_session(self.src, "t1", temporary=True)
        self.addCleanup(s.temporary_workspace.cleanup)
        self.assertFalse(s.writable)
        self.assertNotEqual(Path(s.run_config.db_path), demo_copies.copy_path(self.src))
        self.assertEqual(self._status(s.run_config.db_path), "x")
        self.assertEqual(sha(self.orig), before)

    def test_demo_updated_only_with_active_changes(self):
        open_demo_copy(self.src)
        self._make_original("b")
        self.assertFalse(demo_write_state(self.src)["demo_updated"])
        self._make_original("a")
        self._apply()
        self._make_original("c")
        self.assertTrue(demo_write_state(self.src)["demo_updated"])

    def test_missing_copy_with_corrupt_fingerprint_marks_writes_reset(self):
        open_demo_copy(self.src)
        service, rec = self._apply()
        demo_copies.copy_path(self.src).unlink()
        demo_copies._fingerprint_path(self.src).write_text("garbage")
        open_demo_copy(self.src)
        self.assertEqual(service.log.active_count(), 0)

    def test_adapter_does_not_create_missing_copy(self):
        open_demo_copy(self.src)
        demo_copies.copy_path(self.src).unlink()
        adapter = adapter_for(self.src)
        with self.assertRaises(Exception):
            adapter.check_table("items")
        self.assertFalse(demo_copies.copy_path(self.src).exists())


if __name__ == "__main__":
    unittest.main()
