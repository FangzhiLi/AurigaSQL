"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import hashlib
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from data import demo_copies
from data.models import DataSource


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_original(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t (v) VALUES (?)", [("a",), ("b",)])
    conn.commit()
    conn.close()


def write_row_into(path):
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO t (v) VALUES ('new')")
    conn.commit()
    conn.close()


class DemoCopyCases(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        self.base = tmp / "copies"
        patcher = patch.object(demo_copies, "BASE_DIR", self.base)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.original = tmp / "orig.sqlite"
        make_original(self.original)
        self.src = self.make_source()

    def make_source(self, **kw):
        fields = dict(
            id="demo/one", source_group="Demo", engine="sqlite", display_name="One",
            ready=True, source_type="demo", db_path=self.original,
        )
        fields.update(kw)
        return DataSource(**fields)

    def test_switch_default_on_and_false_turns_off(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AURIGASQL_DEMO_WRITES", None)
            self.assertTrue(demo_copies.demo_writes_enabled())
        with patch.dict(os.environ, {"AURIGASQL_DEMO_WRITES": "FALSE"}):
            self.assertFalse(demo_copies.demo_writes_enabled())

    def test_only_ready_demo_sqlite_is_writable(self):
        self.assertTrue(demo_copies.is_demo_writable(self.src))
        self.assertFalse(demo_copies.is_demo_writable(self.make_source(source_type="user_connection")))
        self.assertFalse(demo_copies.is_demo_writable(self.make_source(ready=False)))
        self.assertFalse(demo_copies.is_demo_writable(self.make_source(engine="duckdb")))
        self.assertFalse(demo_copies.is_demo_writable(self.make_source(db_path=None)))
        with patch.dict(os.environ, {"AURIGASQL_DEMO_WRITES": "false"}):
            self.assertFalse(demo_copies.is_demo_writable(self.src))

    def test_copy_path_uses_safe_id(self):
        self.assertEqual(demo_copies.copy_path(self.src), self.base / "demo_one.sqlite")

    def test_first_open_copies_and_never_touches_original(self):
        before = sha256(self.original)
        st = demo_copies.ensure_copy(self.src)
        self.assertTrue(st.created)
        self.assertFalse(st.recreated)
        self.assertFalse(st.original_changed)
        self.assertEqual(st.path, demo_copies.copy_path(self.src))
        self.assertEqual(sha256(st.path), before)
        self.assertTrue(st.path.with_suffix(".json").exists())
        self.assertFalse(demo_copies.ensure_copy(self.src).created)
        self.assertEqual(sha256(self.original), before)

    def test_existing_copy_is_never_overwritten(self):
        st = demo_copies.ensure_copy(self.src)
        write_row_into(st.path)
        edited = sha256(st.path)
        demo_copies.ensure_copy(self.src)
        self.assertEqual(sha256(st.path), edited)

    def test_concurrent_first_open_makes_one_copy(self):
        results, errors = [], []

        def run():
            try:
                results.append(demo_copies.ensure_copy(self.src))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=run) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(sum(1 for r in results if r.created), 1)
        conn = sqlite3.connect(demo_copies.copy_path(self.src))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM t").fetchone()[0], 2)
        conn.close()
        self.assertEqual([p for p in self.base.iterdir() if ".tmp" in p.name], [])

    def test_missing_copy_with_fingerprint_is_recreated(self):
        demo_copies.ensure_copy(self.src)
        demo_copies.copy_path(self.src).unlink()
        st = demo_copies.ensure_copy(self.src)
        self.assertTrue(st.recreated)
        self.assertFalse(st.created)
        self.assertTrue(st.path.exists())

    def test_original_change_is_detected(self):
        demo_copies.ensure_copy(self.src)
        write_row_into(self.original)
        st = os.stat(self.original)
        os.utime(self.original, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.assertTrue(demo_copies.ensure_copy(self.src).original_changed)

    def test_touch_without_content_change_is_not_a_change(self):
        demo_copies.ensure_copy(self.src)
        st = os.stat(self.original)
        os.utime(self.original, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.assertFalse(demo_copies.ensure_copy(self.src).original_changed)

    def test_overwrite_copy_restores_original(self):
        st = demo_copies.ensure_copy(self.src)
        write_row_into(st.path)
        demo_copies.overwrite_copy(self.src)
        self.assertEqual(sha256(st.path), sha256(self.original))
        self.assertFalse(demo_copies.ensure_copy(self.src).original_changed)

    def test_overwrite_records_new_fingerprint_after_upgrade(self):
        demo_copies.ensure_copy(self.src)
        write_row_into(self.original)
        self.assertTrue(demo_copies.ensure_copy(self.src).original_changed)
        demo_copies.overwrite_copy(self.src)
        self.assertFalse(demo_copies.ensure_copy(self.src).original_changed)

    def test_mtime_only_change_refreshes_fingerprint_once(self):
        demo_copies.ensure_copy(self.src)
        st = os.stat(self.original)
        os.utime(self.original, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        with patch.object(demo_copies, "_sha256", wraps=demo_copies._sha256) as hashed:
            self.assertFalse(demo_copies.original_changed(self.src))
            self.assertEqual(hashed.call_count, 1)
            self.assertFalse(demo_copies.original_changed(self.src))
            self.assertEqual(hashed.call_count, 1)
        recorded = demo_copies._read_fingerprint(self.src)
        self.assertEqual(recorded["mtime_ns"], os.stat(self.original).st_mtime_ns)

    def test_original_changed_false_without_copy(self):
        self.assertFalse(demo_copies.original_changed(self.src))

    def test_zero_byte_copy_is_treated_as_missing(self):
        demo_copies.ensure_copy(self.src)
        demo_copies.copy_path(self.src).write_bytes(b"")
        st = demo_copies.ensure_copy(self.src)
        self.assertTrue(st.recreated)
        self.assertEqual(sha256(st.path), sha256(self.original))


if __name__ == "__main__":
    unittest.main()
