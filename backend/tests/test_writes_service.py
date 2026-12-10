import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from data.models import DataSource
from data.writes import service as service_mod
from data.writes.adapters import DuckdbWriteAdapter, PostgresWriteAdapter, SqliteWriteAdapter, _PgTxn
from data.writes.guard import WriteRejected
from data.writes.log import WriteLog
from data.writes.service import WriteConflict, WriteService, source_lock

PG_DSN = os.environ.get("AURIGASQL_TEST_PG_ADMIN_DSN")


class ServiceCases:
    """Shared behaviour; subclasses provide service, run (raw SQL), rows and the dialect."""

    def preview(self, sql):
        return self.service.preview(task_id="t1", turn=1, sql=sql)

    def test_preview_update_is_pending_and_leaves_data(self):
        rec = self.preview("UPDATE items SET status='x' WHERE id IN (1,2)")
        self.assertEqual(rec.status, "pending")
        self.assertEqual(rec.kind, "update")
        self.assertEqual(rec.table, "items")
        self.assertEqual(rec.pk, ["id"])
        self.assertEqual(sorted(c.after["id"] for c in rec.preview), [1, 2])
        self.assertEqual({c.before["status"] for c in rec.preview}, {"a", "b"})
        self.assertEqual({c.after["status"] for c in rec.preview}, {"x"})
        self.assertEqual(rec.changes, [])
        self.assertEqual(self.rows(), [(1, "a"), (2, "b"), (3, "c")])
        self.assertEqual(self.log.get(rec.id).status, "pending")

    def test_preview_delete_and_insert(self):
        d = self.preview("DELETE FROM items WHERE id = 3")
        self.assertEqual([c.op for c in d.preview], ["delete"])
        self.assertEqual(d.preview[0].before["id"], 3)
        self.assertEqual(d.preview[0].before["status"], "c")
        self.assertIsNone(d.preview[0].after)
        i = self.preview("INSERT INTO items (status) VALUES ('n')")
        self.assertEqual([c.op for c in i.preview], ["insert"])
        self.assertEqual(i.preview[0].after["status"], "n")
        self.assertIsNone(i.preview[0].before)
        self.assertEqual(self.rows(), [(1, "a"), (2, "b"), (3, "c")])

    def test_apply_update_changes_data_and_stores_changes(self):
        rec = self.service.apply(self.preview("UPDATE items SET status='x' WHERE id IN (1,2)").id)
        self.assertEqual(rec.status, "applied")
        self.assertIsNotNone(rec.applied_at)
        self.assertEqual(len(rec.changes), 2)
        self.assertEqual(self.rows(), [(1, "x"), (2, "x"), (3, "c")])
        self.assertEqual(self.log.get(rec.id).status, "applied")

    def test_apply_delete(self):
        rec = self.service.apply(self.preview("DELETE FROM items WHERE id = 3").id)
        self.assertEqual(rec.status, "applied")
        self.assertEqual(self.rows(), [(1, "a"), (2, "b")])

    def test_apply_insert_without_column_list_ignores_generated_pk(self):
        rec = self.service.apply(self.preview("INSERT INTO items (status) VALUES ('n')").id)
        self.assertEqual(rec.status, "applied")
        self.assertEqual(rec.changes[0].after["status"], "n")
        self.assertEqual(len(self.rows()), 4)

    def test_apply_conflict_when_previewed_row_changed(self):
        rec = self.preview("UPDATE items SET status='x' WHERE status IN ('a','b')")
        self.run_sql("UPDATE items SET status='z' WHERE id = 2")
        with self.assertRaises(WriteConflict):
            self.service.apply(rec.id)
        self.assertEqual(self.rows(), [(1, "a"), (2, "z"), (3, "c")])
        self.assertEqual(self.log.get(rec.id).status, "discarded")

    def test_apply_conflict_when_extra_row_matches(self):
        rec = self.preview("DELETE FROM items WHERE status IN ('a','b')")
        self.run_sql("UPDATE items SET status='a' WHERE id = 3")
        with self.assertRaises(WriteConflict):
            self.service.apply(rec.id)
        self.assertEqual(len(self.rows()), 3)

    def test_apply_update_with_volatile_value(self):
        rec = self.service.apply(self.preview(f"UPDATE items SET ts = {self.now} WHERE id = 1").id)
        self.assertEqual(rec.status, "applied")
        self.assertIsNotNone(rec.changes[0].after["ts"])

    def test_apply_insert_with_volatile_value(self):
        rec = self.service.apply(self.preview(f"INSERT INTO items (status, ts) VALUES ('n', {self.now})").id)
        self.assertEqual(rec.status, "applied")
        self.assertEqual(len(self.rows()), 4)

    def test_delete_conflicts_when_non_key_column_changed(self):
        rec = self.preview("DELETE FROM items WHERE id = 3")
        self.run_sql("UPDATE items SET status='zzz' WHERE id = 3")
        with self.assertRaises(WriteConflict):
            self.service.apply(rec.id)
        self.assertEqual(self.rows()[-1], (3, "zzz"))
        self.assertEqual(self.log.get(rec.id).status, "discarded")

    def test_update_conflicts_when_set_column_changed(self):
        rec = self.preview("UPDATE items SET status='x' WHERE id = 1")
        self.run_sql("UPDATE items SET status='other' WHERE id = 1")
        with self.assertRaises(WriteConflict):
            self.service.apply(rec.id)
        self.assertEqual(self.rows()[0], (1, "other"))

    def test_failed_apply_rolls_back_and_discards(self):
        rec = self.preview("INSERT INTO items (id, status) VALUES (10, 'n')")
        self.run_sql("INSERT INTO items (id, status) VALUES (10, 'taken')")
        with self.assertRaises(Exception) as ctx:
            self.service.apply(rec.id)
        self.assertNotIsInstance(ctx.exception, ValueError)
        self.assertEqual(self.log.get(rec.id).status, "discarded")
        self.assertEqual(self.rows()[-1], (10, "taken"))

    def _race(self, second):
        """Run apply on one service while it sits inside run_captured, then `second` on another."""
        entered, release = threading.Event(), threading.Event()
        real = self.adapter

        class Gated:
            def __getattr__(self, name):
                return getattr(real, name)

            def run_captured(self, stmt, **kw):
                entered.set()
                release.wait(10)
                return real.run_captured(stmt, **kw)

        rec = self.preview("INSERT INTO items (status) VALUES ('n')")
        first = WriteService(self.source, Gated(), self.log)
        other = WriteService(self.source, self.adapter, self.log)
        t = threading.Thread(target=first.apply, args=(rec.id,))
        t.start()
        self.assertTrue(entered.wait(10))
        outcome = []

        def run_second():
            try:
                second(other, rec.id)
                outcome.append("ok")
            except ValueError:
                outcome.append("value-error")

        t2 = threading.Thread(target=run_second)
        t2.start()
        t2.join(0.3)
        self.assertTrue(t2.is_alive(), "second caller should wait for the source lock")
        release.set()
        t.join(10)
        t2.join(10)
        return rec, outcome

    def test_two_services_for_one_source_apply_once(self):
        rec, outcome = self._race(lambda svc, wid: svc.apply(wid))
        self.assertEqual(outcome, ["value-error"])
        self.assertEqual(len(self.rows()), 4)
        self.assertEqual(self.log.get(rec.id).status, "applied")

    def test_discard_racing_apply_loses(self):
        rec, outcome = self._race(lambda svc, wid: svc.discard(wid))
        self.assertEqual(outcome, ["value-error"])
        self.assertEqual(self.log.get(rec.id).status, "applied")

    def test_preview_waits_for_the_source_lock(self):
        lock = source_lock(self.source.id)
        outcome = []

        def run_preview():
            try:
                outcome.append(self.preview("UPDATE items SET status='x' WHERE id = 1"))
            except BaseException as exc:  # noqa: BLE001
                outcome.append(exc)

        lock.acquire()
        t = threading.Thread(target=run_preview)
        try:
            t.start()
            t.join(0.3)
            self.assertTrue(t.is_alive(), "preview should wait for the source lock")
        finally:
            lock.release()
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(len(outcome), 1)
        self.assertNotIsInstance(outcome[0], BaseException)
        self.assertEqual(outcome[0].status, "pending")

    def test_rejects_zero_rows(self):
        with self.assertRaises(WriteRejected):
            self.preview("UPDATE items SET status='x' WHERE id = 99")
        self.assertEqual(self.log.for_task("t1"), [])

    def test_rejects_too_many_rows(self):
        with mock.patch.object(service_mod, "MAX_WRITE_ROWS", 2):
            with self.assertRaises(WriteRejected):
                self.preview("UPDATE items SET status='x'")
        self.assertEqual(self.rows(), [(1, "a"), (2, "b"), (3, "c")])

    def test_rejects_update_that_changes_nothing(self):
        with self.assertRaisesRegex(WriteRejected, "^This change would not modify any rows.$"):
            self.preview("UPDATE items SET status='a' WHERE id = 1")
        self.assertEqual(self.log.for_task("t1"), [])
        # One row really changing is enough.
        self.assertEqual(self.preview("UPDATE items SET status='a' WHERE id IN (1, 2)").status, "pending")

    def test_row_limit_comes_from_env(self):
        with mock.patch.dict(os.environ, {"AURIGASQL_TEST_WRITE_MAX_ROWS": "2"}):
            with self.assertRaisesRegex(WriteRejected, "the limit is 2"):
                self.preview("UPDATE items SET status='x'")
            self.assertEqual(self.preview("UPDATE items SET status='x' WHERE id IN (1, 2)").status, "pending")
        for bad in ("", "zero", "0", "-5"):
            with mock.patch.dict(os.environ, {"AURIGASQL_TEST_WRITE_MAX_ROWS": bad}):
                self.assertEqual(service_mod.max_write_rows(), service_mod.MAX_WRITE_ROWS, bad)

    def test_rejects_table_without_primary_key(self):
        with self.assertRaisesRegex(WriteRejected, "primary key"):
            self.preview("UPDATE nopk SET v = 2")

    def test_rejection_categories(self):
        def category(sql):
            with self.assertRaises(WriteRejected) as ctx:
                self.preview(sql)
            return ctx.exception
        self.assertEqual(category("UPDATE items SET status='a' WHERE id = 1").category, "already_matches")
        self.assertEqual(category("UPDATE items SET status='x' WHERE id = 99").category, "no_rows")
        self.assertEqual(category("UPDATE nopk SET v = 2").category, "unsafe_table")
        with mock.patch.dict(os.environ, {"AURIGASQL_TEST_WRITE_MAX_ROWS": "2"}):
            exc = category("UPDATE items SET status='x'")
        self.assertEqual((exc.category, exc.rows, exc.limit), ("too_many_rows", 3, 2))

    def test_rejects_non_write_statement(self):
        with self.assertRaises(WriteRejected):
            self.preview("DROP TABLE items")

    def test_apply_and_discard_require_pending(self):
        applied = self.service.apply(self.preview("DELETE FROM items WHERE id = 1").id)
        with self.assertRaises(ValueError):
            self.service.apply(applied.id)
        with self.assertRaises(ValueError):
            self.service.discard(applied.id)
        gone = self.service.discard(self.preview("DELETE FROM items WHERE id = 2").id)
        self.assertEqual(gone.status, "discarded")
        with self.assertRaises(ValueError):
            self.service.apply(gone.id)
        with self.assertRaises(ValueError):
            self.service.discard(gone.id)
        self.assertEqual(self.rows(), [(2, "b"), (3, "c")])

    def test_apply_unknown_id_raises_key_error(self):
        with self.assertRaises(KeyError):
            self.service.apply("W404")


class SqliteServiceTests(ServiceCases, unittest.TestCase):
    dialect = "sqlite"
    now = "datetime('now')"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "t.db")
        conn = sqlite3.connect(self.db)
        conn.executescript(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, status TEXT, ts TEXT);"
            "INSERT INTO items (id, status) VALUES (1,'a'),(2,'b'),(3,'c');"
            "CREATE TABLE nopk (v INTEGER); INSERT INTO nopk VALUES (1);"
        )
        conn.commit()
        conn.close()
        source = DataSource(id="s", source_group="g", engine="sqlite", display_name="s", ready=True, db_path=self.db)
        self.log = WriteLog(Path(tmp.name) / "log.json")
        self.source = source
        self.adapter = SqliteWriteAdapter(self.db)
        self.service = WriteService(source, self.adapter, self.log)

    def run_sql(self, sql):
        conn = sqlite3.connect(self.db)
        conn.execute(sql)
        conn.commit()
        conn.close()

    def rows(self):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute("SELECT id, status FROM items ORDER BY id").fetchall()
        finally:
            conn.close()


class DuckdbServiceTests(ServiceCases, unittest.TestCase):
    dialect = "duckdb"
    now = "now()::TIMESTAMP"

    def setUp(self):
        import duckdb

        self.duckdb = duckdb
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "t.duckdb")
        with duckdb.connect(self.db) as conn:
            conn.execute("CREATE SEQUENCE items_id START 4")
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY DEFAULT nextval('items_id'), status VARCHAR, ts TIMESTAMP)")
            conn.execute("INSERT INTO items (id, status) VALUES (1,'a'),(2,'b'),(3,'c')")
            conn.execute("CREATE TABLE nopk (v INTEGER)")
            conn.execute("INSERT INTO nopk VALUES (1)")
        source = DataSource(id="s", source_group="g", engine="duckdb", display_name="s", ready=True, db_path=self.db)
        self.log = WriteLog(Path(tmp.name) / "log.json")
        self.source = source
        self.adapter = DuckdbWriteAdapter(self.db)
        self.service = WriteService(source, self.adapter, self.log)

    def run_sql(self, sql):
        with self.duckdb.connect(self.db) as conn:
            conn.execute(sql)

    def rows(self):
        with self.duckdb.connect(self.db, read_only=True) as conn:
            return conn.execute("SELECT id, status FROM items ORDER BY id").fetchall()

    def _concurrent(self, target, name, *, before=(), after=()):
        """Patch target.name so that, the first time it runs inside AurigaSQL's transaction, a second
        connection (one that bypasses DuckdbFileLock, as only such a connection can) runs *before*
        first and *after* once the method returns. Returns that connection and the patch."""
        ext = self.duckdb.connect(self.db)
        self.addCleanup(ext.close)
        original = getattr(target, name)
        fired = []

        def wrapped(*args, **kwargs):
            first = not fired
            fired.append(True)
            for sql in before if first else ():
                ext.execute(sql)
            result = original(*args, **kwargs)
            for sql in after if first else ():
                ext.execute(sql)
            return result

        return ext, mock.patch.object(target, name, wrapped)

    def _applied(self, sql):
        rec = self.service.preview(task_id="t", turn=1, sql=sql)
        self.service.apply(rec.id)
        return rec, self.service.plan_revert([rec.id])

    def test_concurrent_update_during_revert_is_a_conflict(self):
        # DuckDB raises "Conflict on update!" at the statement.
        from data.writes import adapters

        rec, plan = self._applied("UPDATE items SET status = 'mine' WHERE id = 1")
        ext, patch = self._concurrent(
            adapters._DuckdbTxn, "update", before=["BEGIN", "UPDATE items SET status = 'ext' WHERE id = 1"]
        )
        with patch, self.assertRaises(WriteConflict) as caught:
            self.service.execute_revert(plan.id)
        self.assertIn("nothing was reverted. Ask for the revert again.", str(caught.exception))
        self.assertIsInstance(caught.exception.__cause__.__cause__, self.duckdb.TransactionException)
        self.assertEqual(self.log.get(rec.id).status, "applied")
        ext.execute("ROLLBACK")
        ext.close()
        self.service.execute_revert(self.service.plan_revert([rec.id]).id)  # asking again works
        self.assertEqual(self.rows()[0], (1, "a"))

    def test_concurrent_insert_committed_first_fails_the_revert_commit_as_a_conflict(self):
        # Reverting a DELETE re-inserts the row; the other transaction inserts the same key and
        # commits first, so DuckDB fails AurigaSQL's COMMIT ("Failed to commit: PRIMARY KEY ...").
        from data.writes import adapters

        rec, plan = self._applied("DELETE FROM items WHERE id = 3")
        ext, patch = self._concurrent(
            adapters._DuckdbTxn, "insert",
            before=["BEGIN", "INSERT INTO items (id, status) VALUES (3, 'ext')"], after=["COMMIT"],
        )
        with patch, self.assertRaises(WriteConflict):
            self.service.execute_revert(plan.id)
        self.assertEqual(self.log.get(rec.id).status, "applied")
        ext.close()
        self.assertEqual(self.rows()[2], (3, "ext"))

    def test_concurrent_insert_already_committed_is_a_conflict(self):
        # Committed after the revert's checks but before its insert: "Duplicate key" at the statement.
        from data.writes import adapters

        rec, plan = self._applied("DELETE FROM items WHERE id = 3")
        ext, patch = self._concurrent(
            adapters._DuckdbTxn, "insert", before=["INSERT INTO items (id, status) VALUES (3, 'ext')"]
        )
        with patch, self.assertRaises(WriteConflict):
            self.service.execute_revert(plan.id)
        self.assertEqual(self.log.get(rec.id).status, "applied")
        ext.close()
        self.assertEqual(self.rows()[2], (3, "ext"))

    def test_concurrent_delete_during_apply_is_a_conflict(self):
        # DuckDB raises "Conflict on tuple deletion!" when both transactions delete the row.
        rec = self.service.preview(task_id="t", turn=1, sql="DELETE FROM items WHERE id = 2")
        ext, patch = self._concurrent(
            DuckdbWriteAdapter, "_capture", before=["BEGIN", "DELETE FROM items WHERE id = 2"]
        )
        with patch, self.assertRaises(WriteConflict) as caught:
            self.service.apply(rec.id)
        self.assertIn("the write was not applied. Ask for the change again", str(caught.exception))
        self.assertEqual(self.log.get(rec.id).status, "discarded")
        ext.execute("ROLLBACK")
        ext.close()
        self.assertEqual(self.rows()[1], (2, "b"))

    def test_concurrent_delete_during_preview_is_a_conflict(self):
        ext, patch = self._concurrent(
            DuckdbWriteAdapter, "_capture", before=["BEGIN", "DELETE FROM items WHERE id = 2"]
        )
        with patch, self.assertRaises(WriteConflict) as caught:
            self.service.preview(task_id="t", turn=1, sql="DELETE FROM items WHERE id = 2")
        self.assertIn("no preview was made", str(caught.exception))
        ext.execute("ROLLBACK")

    def test_duplicate_key_insert_is_not_reported_as_a_conflict(self):
        # An ordinary INSERT of an existing key raises the same "Duplicate key" as a concurrent
        # insert; outside a revert the agent must see the constraint error to fix its SQL.
        with self.assertRaises(self.duckdb.ConstraintException):
            self.service.preview(task_id="t", turn=1, sql="INSERT INTO items (id, status) VALUES (1, 'dup')")
        rec = self.service.preview(task_id="t", turn=2, sql="INSERT INTO items (id, status) VALUES (9, 'new')")
        self.run_sql("INSERT INTO items (id, status) VALUES (9, 'other')")  # lands between preview and apply
        with self.assertRaises(self.duckdb.ConstraintException):
            self.service.apply(rec.id)
        self.assertEqual(self.log.get(rec.id).status, "discarded")

    def test_duplicate_on_a_unique_column_during_revert_is_not_a_conflict(self):
        # The revert checks only the primary key, so a duplicate on another UNIQUE column may come
        # from an old committed change; asking again would fail the same way, so it is not a conflict.
        self.run_sql("CREATE TABLE coded (id INTEGER PRIMARY KEY, code VARCHAR UNIQUE)")
        self.run_sql("INSERT INTO coded VALUES (1, 'x')")
        rec = self.service.preview(task_id="t", turn=1, sql="DELETE FROM coded WHERE id = 1")
        self.service.apply(rec.id)
        self.run_sql("INSERT INTO coded VALUES (2, 'x')")
        plan = self.service.plan_revert([rec.id])
        with self.assertRaises(self.duckdb.ConstraintException) as caught:
            self.service.execute_revert(plan.id)
        self.assertNotIsInstance(caught.exception, WriteConflict)
        self.assertEqual(self.log.get(rec.id).status, "applied")

    def test_other_engine_transaction_errors_are_not_conflicts(self):
        from data.writes import adapters

        rec, plan = self._applied("UPDATE items SET status = 'mine' WHERE id = 1")
        error = self.duckdb.TransactionException("TransactionContext Error: something else went wrong")
        with mock.patch.object(adapters._DuckdbTxn, "update", side_effect=error):
            with self.assertRaises(self.duckdb.TransactionException) as caught:
                self.service.execute_revert(plan.id)
        self.assertNotIsInstance(caught.exception, WriteConflict)
        self.assertEqual(self.log.get(rec.id).status, "applied")

    def test_agent_reads_wait_for_writes_instead_of_failing(self):
        # DuckDB refuses a read-only connection while this process has the file open read-write
        # (and the reverse), so without the per-file lock reads fail and writes are starved.
        from dbagent.agents import dbtools

        stop = time.monotonic() + 3
        read_errors: list[str] = []
        reads = [0]
        writes: list[float] = []

        def reader():
            while time.monotonic() < stop:
                out = dbtools.run_duckdb_readonly(self.db, "SELECT count(*) FROM items")
                if out.startswith("Error"):
                    read_errors.append(out)
                else:
                    reads[0] += 1

        def writer():
            i = 0
            while time.monotonic() < stop:
                i += 1
                started = time.monotonic()
                rec = self.service.preview(task_id="t", turn=i, sql=f"UPDATE items SET status = 'w{i}' WHERE id = 1")
                self.service.apply(rec.id)
                plan = self.service.plan_revert([rec.id])
                self.service.execute_revert(plan.id)
                writes.append(time.monotonic() - started)

        threads = [threading.Thread(target=reader) for _ in range(2)] + [threading.Thread(target=writer)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(read_errors[:3], [])
        self.assertGreater(reads[0], 0)
        self.assertGreaterEqual(len(writes), 5)
        self.assertLess(max(writes), 2.0)
        self.assertEqual(self.rows(), [(1, "a"), (2, "b"), (3, "c")])


class DuckdbFileLockTests(unittest.TestCase):
    def setUp(self):
        from dbagent.agents.dbtools import DuckdbFileLock

        self.lock = DuckdbFileLock()

    def _start(self, fn):
        t = threading.Thread(target=fn, daemon=True)
        t.start()
        return t

    def test_waiting_writer_blocks_new_readers_but_not_a_nested_read(self):
        order: list[str] = []
        outer_held = threading.Event()
        release_outer = threading.Event()

        def reader_thread():
            with self.lock.shared():
                outer_held.set()
                release_outer.wait(5)
                # A writer is now waiting; a nested read on this thread must not deadlock.
                with self.lock.shared():
                    order.append("nested read")

        def writer_thread():
            with self.lock.exclusive(timeout=5):
                order.append("write")

        def late_reader():
            with self.lock.shared():
                order.append("late read")

        r = self._start(reader_thread)
        self.assertTrue(outer_held.wait(5))
        w = self._start(writer_thread)
        deadline = time.monotonic() + 5
        while not self.lock._writers_waiting and time.monotonic() < deadline:
            time.sleep(0.01)
        late = self._start(late_reader)
        time.sleep(0.1)
        self.assertEqual(order, [])  # the late reader queues behind the waiting writer
        release_outer.set()
        for t in (r, w, late):
            t.join(5)
            self.assertFalse(t.is_alive())
        self.assertEqual(order, ["nested read", "write", "late read"])

    def test_writer_times_out_while_a_reader_is_open_and_lets_readers_through(self):
        held = threading.Event()
        release = threading.Event()

        def reader():
            with self.lock.shared():
                held.set()
                release.wait(5)

        r = self._start(reader)
        self.assertTrue(held.wait(5))
        with self.assertRaises(TimeoutError):
            with self.lock.exclusive(timeout=0.1):
                pass
        with self.lock.shared():  # the timed-out writer no longer blocks readers
            pass
        release.set()
        r.join(5)

    def test_same_path_spellings_share_one_lock(self):
        from dbagent.agents.dbtools import duckdb_file_lock

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.duckdb"
            self.assertIs(duckdb_file_lock(path), duckdb_file_lock(str(Path(tmp) / "." / "x.duckdb")))


@unittest.skipUnless(PG_DSN, "AURIGASQL_TEST_PG_ADMIN_DSN not set")
class PostgresServiceTests(ServiceCases, unittest.TestCase):
    dialect = "postgres"
    now = "now()"

    def setUp(self):
        import psycopg

        self.conn = psycopg.connect(PG_DSN, autocommit=True)
        self.addCleanup(self.conn.close)
        self.conn.execute("DROP TABLE IF EXISTS items, nopk")
        self.addCleanup(lambda: self.conn.execute("DROP TABLE IF EXISTS items, nopk"))
        self.conn.execute("CREATE TABLE items (id SERIAL PRIMARY KEY, status TEXT, ts TIMESTAMPTZ)")
        self.conn.execute("INSERT INTO items (status) VALUES ('a'),('b'),('c')")
        self.conn.execute("CREATE TABLE nopk (v INTEGER)")
        self.conn.execute("INSERT INTO nopk VALUES (1)")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        source = DataSource(id="s", source_group="g", engine="postgres", display_name="s", ready=True, dsn=PG_DSN)
        self.log = WriteLog(Path(tmp.name) / "log.json")
        self.source = source
        self.adapter = PostgresWriteAdapter(PG_DSN)
        self.service = WriteService(source, self.adapter, self.log)

    def run_sql(self, sql):
        self.conn.execute(sql)

    def rows(self):
        return self.conn.execute("SELECT id, status FROM items ORDER BY id").fetchall()

    def test_payloads_name_the_primary_key_columns(self):
        """to_jsonb puts shorter column names first, so the first key of a row is not the key column."""
        from runtime.writes_bridge import plan_payload, write_summary

        self.conn.execute("DROP TABLE IF EXISTS customers")
        self.addCleanup(lambda: self.conn.execute("DROP TABLE IF EXISTS customers"))
        self.conn.execute("CREATE TABLE customers (customer_id INT PRIMARY KEY, name TEXT)")
        self.conn.execute("INSERT INTO customers VALUES (7, 'Ann')")
        rec = self.preview("UPDATE customers SET name = 'Bo' WHERE customer_id = 7")
        self.assertEqual(next(iter(rec.preview[0].after)), "name")
        self.assertEqual(write_summary(rec)["pk"], ["customer_id"])
        applied = self.service.apply(rec.id)
        plan = self.service.plan_revert([applied.id])
        self.assertEqual(plan_payload(plan, "s")["writes"][0]["pk"], ["customer_id"])

    def test_serial_insert_preview_id_differs_but_apply_succeeds(self):
        rec = self.preview("INSERT INTO items (status) VALUES ('n')")
        preview_id = rec.preview[0].after["id"]
        applied = self.service.apply(rec.id)
        self.assertEqual(applied.status, "applied")
        real_id = applied.changes[0].after["id"]
        self.assertNotEqual(preview_id, real_id)
        self.assertIn((real_id, "n"), self.rows())

    def test_concurrent_preview_apply_revert_does_not_deadlock(self):
        self.conn.execute("INSERT INTO items (status) VALUES ('d'),('e'),('f')")
        before = self.rows()
        real_fetch = _PgTxn.fetch

        def delayed_fetch(txn, *args, **kwargs):
            res = real_fetch(txn, *args, **kwargs)
            # Widen the RowShareLock -> RowExclusiveLock window inside execute_revert.
            time.sleep(0.05)
            return res

        n_threads = 6
        iters = 4
        barrier = threading.Barrier(n_threads)
        errors = []

        def worker(row_id):
            barrier.wait()
            for turn in range(iters):
                try:
                    rec = self.service.preview(
                        task_id=f"t{row_id}",
                        turn=turn,
                        sql=f"UPDATE items SET status = 'w{row_id}_{turn}' WHERE id = {row_id}",
                    )
                    self.service.apply(rec.id)
                    plan = self.service.plan_revert([rec.id])
                    self.service.execute_revert(plan.id)
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)
                    return

        with mock.patch.object(_PgTxn, "fetch", delayed_fetch):
            threads = [threading.Thread(target=worker, args=(i + 1,)) for i in range(n_threads)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
        self.assertTrue(all(not t.is_alive() for t in threads), "worker thread did not finish")
        self.assertEqual(errors, [])
        self.assertEqual(self.rows(), before)


class SameEffectTests(unittest.TestCase):
    def test_insert_compares_only_row_count(self):
        from data.writes.adapters import RowChange
        from data.writes.guard import WriteStatement
        from data.writes.service import same_effect

        stmt = WriteStatement("insert", "t", ("v",), "")
        a = [RowChange("insert", None, {"id": 1, "v": 1})]
        b = [RowChange("insert", None, {"id": 2, "v": 7})]
        self.assertTrue(same_effect(stmt, a, b, ["id"]))
        self.assertFalse(same_effect(stmt, a, a + b, ["id"]))

    def test_row_order_does_not_matter(self):
        from data.writes.adapters import RowChange
        from data.writes.guard import WriteStatement
        from data.writes.service import same_effect

        stmt = WriteStatement("update", "t", ("v",), "")
        r1 = RowChange("update", {"id": 1, "v": 0}, {"id": 1, "v": 9})
        r2 = RowChange("update", {"id": 2, "v": 0}, {"id": 2, "v": 9})
        self.assertTrue(same_effect(stmt, [r1, r2], [r2, r1], ["id"]))


if __name__ == "__main__":
    unittest.main()
