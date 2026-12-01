import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from data.models import DataSource
from data.writes import service as service_mod
from data.writes.adapters import PostgresWriteAdapter, SqliteWriteAdapter
from data.writes.guard import WriteRejected
from data.writes.log import WriteLog
from data.writes.service import WriteConflict, WriteService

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
        self.assertEqual(rec.changes, [])
        self.assertEqual(self.rows(), [(1, "a"), (2, "b"), (3, "c")])
        self.assertEqual(self.log.get(rec.id).status, "pending")

    def test_preview_delete_and_insert(self):
        d = self.preview("DELETE FROM items WHERE id = 3")
        self.assertEqual([c.op for c in d.preview], ["delete"])
        i = self.preview("INSERT INTO items (status) VALUES ('n')")
        self.assertEqual([c.op for c in i.preview], ["insert"])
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

    def test_rejects_zero_rows(self):
        with self.assertRaises(WriteRejected):
            self.preview("UPDATE items SET status='x' WHERE id = 99")
        self.assertEqual(self.log.for_task("t1"), [])

    def test_rejects_too_many_rows(self):
        with mock.patch.object(service_mod, "MAX_WRITE_ROWS", 2):
            with self.assertRaises(WriteRejected):
                self.preview("UPDATE items SET status='x'")
        self.assertEqual(self.rows(), [(1, "a"), (2, "b"), (3, "c")])

    def test_rejects_table_without_primary_key(self):
        with self.assertRaisesRegex(WriteRejected, "primary key"):
            self.preview("UPDATE nopk SET v = 2")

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

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "t.db")
        conn = sqlite3.connect(self.db)
        conn.executescript(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, status TEXT);"
            "INSERT INTO items VALUES (1,'a'),(2,'b'),(3,'c');"
            "CREATE TABLE nopk (v INTEGER); INSERT INTO nopk VALUES (1);"
        )
        conn.commit()
        conn.close()
        source = DataSource(id="s", source_group="g", engine="sqlite", display_name="s", ready=True, db_path=self.db)
        self.log = WriteLog(Path(tmp.name) / "log.json")
        self.service = WriteService(source, SqliteWriteAdapter(self.db), self.log)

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


@unittest.skipUnless(PG_DSN, "AURIGASQL_TEST_PG_ADMIN_DSN not set")
class PostgresServiceTests(ServiceCases, unittest.TestCase):
    dialect = "postgres"

    def setUp(self):
        import psycopg

        self.conn = psycopg.connect(PG_DSN, autocommit=True)
        self.addCleanup(self.conn.close)
        self.conn.execute("DROP TABLE IF EXISTS items, nopk")
        self.addCleanup(lambda: self.conn.execute("DROP TABLE IF EXISTS items, nopk"))
        self.conn.execute("CREATE TABLE items (id SERIAL PRIMARY KEY, status TEXT)")
        self.conn.execute("INSERT INTO items (status) VALUES ('a'),('b'),('c')")
        self.conn.execute("CREATE TABLE nopk (v INTEGER)")
        self.conn.execute("INSERT INTO nopk VALUES (1)")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        source = DataSource(id="s", source_group="g", engine="postgres", display_name="s", ready=True, dsn=PG_DSN)
        self.log = WriteLog(Path(tmp.name) / "log.json")
        self.service = WriteService(source, PostgresWriteAdapter(PG_DSN), self.log)

    def run_sql(self, sql):
        self.conn.execute(sql)

    def rows(self):
        return self.conn.execute("SELECT id, status FROM items ORDER BY id").fetchall()

    def test_serial_insert_preview_id_differs_but_apply_succeeds(self):
        rec = self.preview("INSERT INTO items (status) VALUES ('n')")
        preview_id = rec.preview[0].after["id"]
        applied = self.service.apply(rec.id)
        self.assertEqual(applied.status, "applied")
        real_id = applied.changes[0].after["id"]
        self.assertNotEqual(preview_id, real_id)
        self.assertIn((real_id, "n"), self.rows())


class SameEffectTests(unittest.TestCase):
    def test_insert_with_explicit_pk_compares_it(self):
        from data.writes.adapters import RowChange
        from data.writes.guard import WriteStatement
        from data.writes.service import same_effect

        stmt = WriteStatement("insert", "t", ("id", "v"), "")
        a = [RowChange("insert", None, {"id": 1, "v": 1})]
        b = [RowChange("insert", None, {"id": 2, "v": 1})]
        self.assertFalse(same_effect(stmt, a, b, ["id"]))
        self.assertTrue(same_effect(stmt, a, list(a), ["id"]))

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
