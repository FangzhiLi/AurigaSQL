import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from data.models import DataSource
from data.writes.adapters import (
    DuckDbWriteAdapter, PostgresWriteAdapter, RowChange, SqliteWriteAdapter, _DuckDbTxn, _PgTxn, _SqliteTxn,
)
from data.writes.log import WriteLog, WriteRecord
from data.writes.service import WriteConflict, WriteService, _compensate, source_lock

PG_DSN = os.environ.get("AURIGASQL_TEST_PG_ADMIN_DSN")

SEED_SQL = [
    "INSERT INTO rv_orders (id, status, amount, shipped_at, note, x) VALUES (1, 'pending', 10.00, NULL, NULL, 0.1)",
    "INSERT INTO rv_orders (id, status, amount, shipped_at, note, x) "
    "VALUES (2, 'pending', 20.50, NULL, 'it''s \"quoted\"', 0.30000000000000004)",
    "INSERT INTO rv_orders (id, status, amount, shipped_at, note, x) "
    "VALUES (3, 'shipped', 5.25, '2024-01-02 03:04:05.123456', NULL, 2.718281828459045)",
    "INSERT INTO rv_pairs (a, b, v) VALUES (1, 1, 'a'), (1, 2, 'b'), (2, 2, 'c')",
]


class RevertCases:
    """Shared behaviour; subclasses provide service, log, source, adapter, txn_cls, run_sql and snapshot."""

    def write(self, sql, task_id="A"):
        rec = self.service.preview(task_id=task_id, turn=0, sql=sql, thread_label=f"thread {task_id}")
        return self.service.apply(rec.id)

    def ids(self, records):
        return [r.id for r in records]

    def assert_reverted(self, plan, *write_ids):
        for wid in write_ids:
            rec = self.log.get(wid)
            self.assertEqual(rec.status, "reverted")
            self.assertEqual(rec.reverted_by, plan.id)

    def assert_applied(self, *write_ids):
        for wid in write_ids:
            self.assertEqual(self.log.get(wid).status, "applied")

    # ---- case 3: one write, nothing else touched its rows ----

    def test_revert_update_restores_exact_rows(self):
        original = self.snapshot()
        w1 = self.write("UPDATE rv_orders SET amount = 1.11, shipped_at = NULL, note = 'n''ew', x = 9.5 WHERE id IN (2, 3)")
        changed = self.snapshot()
        self.assertNotEqual(changed, original)
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "ok")
        self.assertEqual(plan.target_ids, [w1.id])
        self.assertEqual(self.ids(plan.writes), [w1.id])
        self.assertEqual(plan.blocked_rows, [])
        self.assertTrue(plan.id.startswith("R"))
        self.assertEqual(self.snapshot(), changed, "planning must not change data")
        done = self.service.execute_revert(plan.id)
        self.assertEqual(self.ids(done), [w1.id])
        self.assertEqual(self.snapshot(), original)
        self.assert_reverted(plan, w1.id)
        self.assertEqual([(r["id"], r["write_ids"]) for r in self.log.reverts()], [(plan.id, [w1.id])])

    def test_revert_delete_restores_exact_rows(self):
        original = self.snapshot()
        w1 = self.write("DELETE FROM rv_orders WHERE id IN (2, 3)")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "ok")
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)
        self.assert_reverted(plan, w1.id)

    def test_revert_insert_deletes_the_key_produced_at_apply(self):
        original = self.snapshot()
        w1 = self.write("INSERT INTO rv_orders (status, amount, note) VALUES ('new', 3.30, 'x')")
        self.assertEqual(len(self.snapshot()[0]), 4)
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "ok")
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)

    def test_revert_update_that_changes_the_primary_key(self):
        original = self.snapshot()
        w1 = self.write("UPDATE rv_pairs SET a = a + 10 WHERE a = 1")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "ok")
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)

    # ---- case 5: later AurigaSQL writes on the same rows cascade ----

    def test_two_tasks_on_one_row_cascade(self):
        original = self.snapshot()
        w1 = self.write("UPDATE rv_orders SET status = 'one', amount = 1.00 WHERE id = 1", task_id="A")
        w2 = self.write("UPDATE rv_orders SET status = 'two', note = 'b' WHERE id = 1", task_id="B")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "cascade")
        self.assertEqual(plan.target_ids, [w1.id])
        self.assertEqual(self.ids(plan.writes), [w2.id, w1.id])
        self.assertEqual(plan.writes[0].thread_label, "thread B")
        done = self.service.execute_revert(plan.id)
        self.assertEqual(self.ids(done), [w2.id, w1.id])
        self.assertEqual(self.snapshot(), original)
        self.assert_reverted(plan, w1.id, w2.id)
        self.assertEqual([r["write_ids"] for r in self.log.reverts()], [[w2.id, w1.id]])

    def test_chain_of_three_writes_on_one_row(self):
        original = self.snapshot()
        w1 = self.write("UPDATE rv_orders SET status = 's1' WHERE id = 2")
        w2 = self.write("UPDATE rv_orders SET status = 's2' WHERE id = 2", task_id="B")
        w3 = self.write("UPDATE rv_orders SET status = 's3' WHERE id = 2", task_id="C")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "cascade")
        self.assertEqual(self.ids(plan.writes), [w3.id, w2.id, w1.id])
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)
        self.assert_reverted(plan, w1.id, w2.id, w3.id)

    def test_later_write_on_other_rows_is_not_cascaded(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        w2 = self.write("UPDATE rv_orders SET status = 'y' WHERE id = 2", task_id="B")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "ok")
        self.assertEqual(self.ids(plan.writes), [w1.id])
        self.service.execute_revert(plan.id)
        statuses = [row[1] for row in self.snapshot()[0]]
        self.assertEqual(statuses, ["pending", "y", "shipped"])
        self.assert_applied(w2.id)

    def test_earlier_write_on_same_row_is_not_cascaded(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        w2 = self.write("UPDATE rv_orders SET status = 'y' WHERE id = 1", task_id="B")
        plan = self.service.plan_revert([w2.id])
        self.assertEqual(plan.status, "ok")
        self.assertEqual(self.ids(plan.writes), [w2.id])
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot()[0][0][1], "x")
        self.assert_applied(w1.id)

    def test_insert_then_delete_cascade_reinserts_then_deletes(self):
        original = self.snapshot()
        w1 = self.write("INSERT INTO rv_orders (id, status, amount, note, x) VALUES (9, 'new', 7.70, 'q''t', 0.25)")
        w2 = self.write("DELETE FROM rv_orders WHERE id = 9", task_id="B")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "cascade")
        self.assertEqual(self.ids(plan.writes), [w2.id, w1.id])
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)

    def test_reverting_only_the_delete_brings_back_the_inserted_row(self):
        w1 = self.write("INSERT INTO rv_orders (id, status, amount, note, x) VALUES (9, 'new', 7.70, 'q''t', 0.25)")
        with_row = self.snapshot()
        w2 = self.write("DELETE FROM rv_orders WHERE id = 9", task_id="B")
        plan = self.service.plan_revert([w2.id])
        self.assertEqual(plan.status, "ok")
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), with_row)
        self.assert_applied(w1.id)

    def test_multi_column_primary_key_cascade(self):
        original = self.snapshot()
        w1 = self.write("UPDATE rv_pairs SET v = 'x' WHERE a = 1")
        w2 = self.write("UPDATE rv_pairs SET v = 'y' WHERE b = 2", task_id="B")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "cascade")
        self.assertEqual(self.ids(plan.writes), [w2.id, w1.id])
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)

    def test_equal_applied_at_still_cascades(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        w2 = self.write("UPDATE rv_orders SET status = 'y' WHERE id = 1", task_id="B")
        for rec in (w1, w2):
            rec.applied_at = 1000.0
            self.log.update(rec)
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "cascade")
        self.assertEqual(self.ids(plan.writes), [w2.id, w1.id])

    # ---- one round with several writes ----

    def test_round_with_two_writes_reverts_newest_first(self):
        original = self.snapshot()
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        w2 = self.write("UPDATE rv_orders SET status = 'y' WHERE id = 1")
        plan = self.service.plan_revert([w1.id, w2.id])
        self.assertEqual(plan.status, "ok")
        self.assertEqual(self.ids(plan.writes), [w2.id, w1.id])
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)
        self.assert_reverted(plan, w1.id, w2.id)

    def test_writes_on_two_tables_in_one_plan(self):
        original = self.snapshot()
        w1 = self.write("DELETE FROM rv_orders WHERE id = 1")
        w2 = self.write("UPDATE rv_pairs SET v = 'z' WHERE a = 2")
        plan = self.service.plan_revert([w1.id, w2.id])
        self.assertEqual(plan.status, "ok")
        self.assertEqual(self.ids(plan.writes), [w2.id, w1.id])
        self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)

    # ---- case 4: rows changed outside AurigaSQL block the revert ----

    def test_external_change_blocks(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id IN (1, 2)")
        self.run_sql("UPDATE rv_orders SET note = 'outside' WHERE id = 2")
        before = self.snapshot()
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "blocked")
        self.assertEqual([(r["table"], r["key"]) for r in plan.blocked_rows], [("rv_orders", {"id": 2})])
        self.assertEqual(plan.blocked_rows[0]["current"]["note"], "outside")
        self.assertIn("outside AurigaSQL", plan.reason)
        with self.assertRaises(WriteConflict):
            self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), before)
        self.assert_applied(w1.id)
        self.assertEqual(self.log.reverts(), [])

    def test_external_change_inside_cascade_blocks_and_leaves_later_write(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        w2 = self.write("UPDATE rv_orders SET status = 'y' WHERE id IN (1, 2)", task_id="B")
        self.run_sql("UPDATE rv_orders SET status = 'outside' WHERE id = 2")
        before = self.snapshot()
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "blocked")
        self.assertEqual(self.ids(plan.writes), [w2.id, w1.id])
        self.assertEqual([r["key"] for r in plan.blocked_rows], [{"id": 2}])
        with self.assertRaises(WriteConflict):
            self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), before)
        self.assert_applied(w1.id, w2.id)

    def test_external_delete_of_inserted_row_blocks(self):
        w1 = self.write("INSERT INTO rv_orders (id, status) VALUES (9, 'new')")
        self.run_sql("DELETE FROM rv_orders WHERE id = 9")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "blocked")
        self.assertIsNone(plan.blocked_rows[0]["current"])

    def test_external_reinsert_of_deleted_row_blocks(self):
        w1 = self.write("DELETE FROM rv_orders WHERE id = 3")
        self.run_sql("INSERT INTO rv_orders (id, status) VALUES (3, 'back')")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "blocked")
        self.assertIsNone(plan.blocked_rows[0]["expected"])

    def test_external_edit_between_two_writes_blocks(self):
        w1 = self.write("UPDATE rv_orders SET status = 'w1' WHERE id = 1")
        self.run_sql("UPDATE rv_orders SET note = 'EXTERNAL' WHERE id = 1")
        w2 = self.write("UPDATE rv_orders SET status = 'w2' WHERE id = 1", task_id="B")
        before = self.snapshot()
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "blocked")
        self.assertEqual(self.ids(plan.writes), [w2.id, w1.id])
        self.assertEqual([(r["table"], r["key"]) for r in plan.blocked_rows], [("rv_orders", {"id": 1})])
        self.assertIn("outside AurigaSQL", plan.reason)
        with self.assertRaises(WriteConflict):
            self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), before)
        self.assert_applied(w1.id, w2.id)

    def test_external_delete_between_update_and_reinsert_blocks(self):
        w1 = self.write("UPDATE rv_orders SET status = 'w1' WHERE id = 3")
        self.run_sql("DELETE FROM rv_orders WHERE id = 3")
        w2 = self.write("INSERT INTO rv_orders (id, status) VALUES (3, 'w2')", task_id="B")
        before = self.snapshot()
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "blocked")
        self.assertEqual(self.ids(plan.writes), [w2.id, w1.id])
        self.assertEqual([r["key"] for r in plan.blocked_rows], [{"id": 3}])
        with self.assertRaises(WriteConflict):
            self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), before)
        self.assert_applied(w1.id, w2.id)

    def test_earlier_write_on_a_later_targets_rows_is_not_pulled_in(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        w2 = self.write("UPDATE rv_orders SET status = 'y' WHERE id = 2", task_id="B")
        w3 = self.write("UPDATE rv_orders SET status = 'z' WHERE id = 2")
        plan = self.service.plan_revert([w1.id, w3.id])
        self.assertEqual(plan.status, "ok")
        self.assertEqual(self.ids(plan.writes), [w3.id, w1.id])
        self.service.execute_revert(plan.id)
        self.assertEqual([row[1] for row in self.snapshot()[0]], ["pending", "y", "shipped"])
        self.assert_applied(w2.id)

    def test_compensation_refuses_rows_that_are_not_there(self):
        before = self.snapshot()

        def rec(change):
            return WriteRecord(
                id="W99", source_id=self.source.id, task_id="A", turn=0, table="rv_orders", kind=change.op,
                sql="", pk=["id"], preview=[], changes=[change], status="applied", created_at=0.0, applied_at=0.0,
            )

        row = {"id": 42, "status": "s", "amount": None, "shipped_at": None, "note": None, "x": None}
        ghost_update = rec(RowChange("update", row, dict(row, status="t")))
        ghost_insert = rec(RowChange("insert", None, row))
        for bad in (ghost_update, ghost_insert):
            with self.assertRaises(WriteConflict):
                with self.adapter.transaction() as tx:
                    tx.update("rv_orders", ["id"], [{"id": 1, "status": "touched"}])
                    _compensate(tx, bad)
        self.assertEqual(self.snapshot(), before)

    def test_revert_with_percent_sign_in_names(self):
        """BIRD's california_schools has columns like "Percent (%) Eligible Free (K-12)"."""
        self.run_sql('DROP TABLE IF EXISTS "pct%t"')
        self.addCleanup(lambda: self.run_sql('DROP TABLE IF EXISTS "pct%t"'))
        self.run_sql('CREATE TABLE "pct%t" ("id%" INTEGER PRIMARY KEY, "Rate (%)" REAL, "50%s" TEXT)')
        self.run_sql('INSERT INTO "pct%t" ("id%", "Rate (%)", "50%s") VALUES (1, 0.5, \'a\'), (2, 0.25, \'b\')')
        w1 = self.write('UPDATE "pct%t" SET "Rate (%)" = 0.75, "50%s" = \'x\' WHERE "id%" = 1')
        w2 = self.write('DELETE FROM "pct%t" WHERE "id%" = 2')
        w3 = self.write('INSERT INTO "pct%t" ("id%", "Rate (%)", "50%s") VALUES (3, 1.0, \'c\')')
        plan = self.service.plan_revert([w1.id, w2.id, w3.id])
        self.assertEqual(plan.status, "ok")
        self.service.execute_revert(plan.id)
        self.assert_reverted(plan, w1.id, w2.id, w3.id)
        with self.adapter.transaction() as tx:
            rows = tx.fetch("pct%t", ["id%"], [(1,), (2,), (3,)])
        self.assertEqual([(r or {}).get("50%s") for r in rows.values()], ["a", "b", None])

    # ---- execution guarantees ----

    def test_failure_mid_revert_changes_nothing(self):
        w1 = self.write("DELETE FROM rv_orders WHERE id = 3")
        w2 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        before = self.snapshot()
        plan = self.service.plan_revert([w1.id, w2.id])
        real_update = self.txn_cls.update
        with mock.patch.object(self.txn_cls, "update", autospec=True, side_effect=real_update) as upd, \
                mock.patch.object(self.txn_cls, "insert", autospec=True, side_effect=RuntimeError("boom")):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                self.service.execute_revert(plan.id)
        self.assertTrue(upd.called, "the newer write must have been compensated before the failure")
        self.assertEqual(self.snapshot(), before)
        self.assert_applied(w1.id, w2.id)
        self.assertEqual(self.log.reverts(), [])

    def test_external_change_between_plan_and_execute_conflicts(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "ok")
        self.run_sql("UPDATE rv_orders SET status = 'outside' WHERE id = 1")
        before = self.snapshot()
        with self.assertRaises(WriteConflict):
            self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), before)
        self.assert_applied(w1.id)

    def test_new_write_on_same_rows_between_plan_and_execute_conflicts(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        plan = self.service.plan_revert([w1.id])
        w2 = self.write("UPDATE rv_orders SET status = 'y' WHERE id = 1", task_id="B")
        before = self.snapshot()
        with self.assertRaises(WriteConflict):
            self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), before)
        self.assert_applied(w1.id, w2.id)

    def test_plan_requires_applied_writes(self):
        pending = self.service.preview(task_id="A", turn=0, sql="UPDATE rv_orders SET status = 'x' WHERE id = 1")
        with self.assertRaises(ValueError):
            self.service.plan_revert([pending.id])
        with self.assertRaises(ValueError):
            self.service.plan_revert([])
        with self.assertRaises(KeyError):
            self.service.plan_revert(["W404"])

    def test_execute_twice_and_reverted_writes(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        plan = self.service.plan_revert([w1.id])
        self.service.execute_revert(plan.id)
        with self.assertRaises(ValueError):
            self.service.execute_revert(plan.id)
        with self.assertRaises(ValueError):
            self.service.plan_revert([w1.id])
        with self.assertRaises(KeyError):
            self.service.execute_revert("R404")
        self.assertEqual(len(self.log.reverts()), 1)

    def test_execute_waits_for_the_source_lock(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        plan = self.service.plan_revert([w1.id])
        lock = source_lock(self.source.id)
        lock.acquire()
        t = threading.Thread(target=self.service.execute_revert, args=(plan.id,))
        try:
            t.start()
            t.join(0.3)
            self.assertTrue(t.is_alive(), "execute_revert should wait for the source lock")
            self.assert_applied(w1.id)
        finally:
            lock.release()
        t.join(10)
        self.assert_reverted(plan, w1.id)


    # ---- the log and the data after a crash or a failed log save ----

    def fail_saves_from(self, n):
        """The n-th log save from now on, and every later one, raises (the disk filled up, say)."""
        real = WriteLog._save
        count = {"n": 0}

        def save(log):
            count["n"] += 1
            if count["n"] >= n:
                raise OSError("disk full (test)")
            return real(log)

        return mock.patch.object(WriteLog, "_save", save)

    def restart(self):
        log = WriteLog(self.log._path)
        return log, WriteService(self.source, self.adapter, log)

    def preview(self, sql):
        return self.service.preview(task_id="A", turn=0, sql=sql)

    def test_log_save_failing_after_the_apply_commit_is_settled_on_restart(self):
        original = self.snapshot()
        rec = self.preview("UPDATE rv_orders SET status = 'x' WHERE id IN (1, 2)")
        with self.fail_saves_from(2):  # save 1 is the intent, before the commit; save 2 comes after it
            with self.assertRaises(OSError):
                self.service.apply(rec.id)
        self.assertNotEqual(self.snapshot(), original)
        log, service = self.restart()
        self.assertEqual(log.get(rec.id).status, "applied")
        plan = service.plan_revert([rec.id])
        self.assertEqual(plan.status, "ok")
        service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)

    def test_log_save_failing_before_the_apply_commit_changes_nothing(self):
        original = self.snapshot()
        rec = self.preview("DELETE FROM rv_orders WHERE id = 3")
        with self.fail_saves_from(1):
            with self.assertRaises(OSError):
                self.service.apply(rec.id)
        self.assertEqual(self.snapshot(), original)
        log, _ = self.restart()
        self.assertEqual(log.get(rec.id).status, "discarded")

    def test_log_save_failing_after_the_revert_commit_is_settled_on_restart(self):
        original = self.snapshot()
        w1 = self.write("UPDATE rv_orders SET status = 'a' WHERE id = 1")
        w2 = self.write("UPDATE rv_orders SET status = 'b' WHERE id = 1")
        plan = self.service.plan_revert([w1.id])
        self.assertEqual(plan.status, "cascade")
        with self.fail_saves_from(2):
            with self.assertRaises(OSError):
                self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), original)
        log, _ = self.restart()
        for wid in (w1.id, w2.id):
            self.assertEqual(log.get(wid).status, "reverted")
            self.assertEqual(log.get(wid).reverted_by, plan.id)
        self.assertEqual([(r["id"], sorted(r["write_ids"])) for r in log.reverts()], [(plan.id, sorted([w1.id, w2.id]))])

    def test_log_save_failing_before_the_revert_commit_changes_nothing(self):
        w1 = self.write("UPDATE rv_orders SET status = 'a' WHERE id = 1")
        changed = self.snapshot()
        plan = self.service.plan_revert([w1.id])
        with self.fail_saves_from(1):
            with self.assertRaises(OSError):
                self.service.execute_revert(plan.id)
        self.assertEqual(self.snapshot(), changed)
        self.assert_applied(w1.id)
        log, service = self.restart()
        self.assertEqual(log.get(w1.id).status, "applied")
        self.assertEqual(service.plan_revert([w1.id]).status, "ok")

    def test_restart_discards_a_write_that_died_before_its_commit(self):
        original = self.snapshot()
        rec = self.preview("UPDATE rv_orders SET status = 'x' WHERE id = 2")
        rec.status, rec.changes, rec.applied_at = "applying", list(rec.preview), time.time()
        self.log.update(rec)
        log, _ = self.restart()
        self.assertEqual(log.get(rec.id).status, "discarded")
        self.assertEqual(log.get(rec.id).changes, [])
        self.assertEqual(self.snapshot(), original)

    def test_restart_keeps_writes_applied_when_the_revert_died_before_its_commit(self):
        w1 = self.write("INSERT INTO rv_pairs (a, b, v) VALUES (9, 9, 'n')")
        rec = self.log.get(w1.id)
        rec.status, rec.reverted_by = "reverting", "R99"
        self.log.update(rec)
        log, service = self.restart()
        self.assertEqual(log.get(w1.id).status, "applied")
        self.assertIsNone(log.get(w1.id).reverted_by)
        self.assertEqual(log.reverts(), [])
        self.assertEqual(service.plan_revert([w1.id]).status, "ok")

    def test_unsettled_write_whose_rows_match_neither_side_stays_applied(self):
        rec = self.preview("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        rec.status, rec.changes, rec.applied_at = "applying", list(rec.preview), time.time()
        self.log.update(rec)
        self.run_sql("UPDATE rv_orders SET status = 'outside' WHERE id = 1")
        log, service = self.restart()
        self.assertEqual(log.get(rec.id).status, "applied")
        self.assertEqual(service.plan_revert([rec.id]).status, "blocked")

    def test_unsettled_write_is_settled_by_the_next_operation(self):
        w1 = self.write("UPDATE rv_orders SET status = 'x' WHERE id = 1")
        rec = self.log.get(w1.id)
        rec.status = "applying"  # as if the save after the commit was lost
        self.log.update(rec)
        log = WriteLog(self.log._path)
        with source_lock(self.source.id):  # e.g. open_demo_copy builds the service under the lock
            service = WriteService(self.source, self.adapter, log)
        self.assertEqual(log.get(w1.id).status, "applying")
        self.assertEqual(service.plan_revert([w1.id]).status, "ok")
        self.assertEqual(log.get(w1.id).status, "applied")

    def test_a_revert_saves_the_log_twice_however_many_writes_it_reverts(self):
        writes = [self.write(f"UPDATE rv_orders SET status = 's{i}' WHERE id = 1") for i in range(6)]
        plan = self.service.plan_revert([writes[0].id])
        self.assertEqual(len(plan.writes), 6)
        real = WriteLog._save
        with mock.patch.object(WriteLog, "_save", autospec=True, side_effect=real) as save:
            self.service.execute_revert(plan.id)
        self.assertEqual(save.call_count, 2)


class SqliteRevertTests(RevertCases, unittest.TestCase):
    txn_cls = _SqliteTxn

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "t.db")
        conn = sqlite3.connect(self.db)
        conn.execute(
            "CREATE TABLE rv_orders (id INTEGER PRIMARY KEY, status TEXT, amount NUMERIC(10,2), "
            "shipped_at TIMESTAMP NULL, note TEXT NULL, x REAL)"
        )
        conn.execute("CREATE TABLE rv_pairs (a INTEGER, b INTEGER, v TEXT, PRIMARY KEY (a, b))")
        for sql in SEED_SQL:
            conn.execute(sql)
        conn.commit()
        conn.close()
        self.source = DataSource(id="s-sqlite", source_group="g", engine="sqlite", display_name="s", ready=True, db_path=self.db)
        self.log = WriteLog(Path(tmp.name) / "log.json")
        self.adapter = SqliteWriteAdapter(self.db)
        self.service = WriteService(self.source, self.adapter, self.log)

    def run_sql(self, sql):
        conn = sqlite3.connect(self.db)
        conn.execute(sql)
        conn.commit()
        conn.close()

    def snapshot(self):
        conn = sqlite3.connect(self.db)
        try:
            return (
                conn.execute("SELECT *, typeof(amount), typeof(x) FROM rv_orders ORDER BY id").fetchall(),
                conn.execute("SELECT * FROM rv_pairs ORDER BY a, b").fetchall(),
            )
        finally:
            conn.close()


class DuckDbRevertTests(RevertCases, unittest.TestCase):
    txn_cls = _DuckDbTxn

    def setUp(self):
        import duckdb

        self.duckdb = duckdb
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "t.duckdb")
        with duckdb.connect(self.db) as conn:
            conn.execute("CREATE SEQUENCE rv_orders_id START 4")
            conn.execute(
                "CREATE TABLE rv_orders (id INTEGER PRIMARY KEY DEFAULT nextval('rv_orders_id'), status VARCHAR, "
                "amount DECIMAL(10,2), shipped_at TIMESTAMP NULL, note VARCHAR NULL, x DOUBLE)"
            )
            conn.execute("CREATE TABLE rv_pairs (a INTEGER, b INTEGER, v VARCHAR, PRIMARY KEY (a, b))")
            for sql in SEED_SQL:
                conn.execute(sql)
        self.source = DataSource(id="s-duckdb", source_group="g", engine="duckdb", display_name="s", ready=True, db_path=self.db)
        self.log = WriteLog(Path(tmp.name) / "log.json")
        self.adapter = DuckDbWriteAdapter(self.db)
        self.service = WriteService(self.source, self.adapter, self.log)

    def run_sql(self, sql):
        with self.duckdb.connect(self.db) as conn:
            conn.execute(sql)

    def snapshot(self):
        with self.duckdb.connect(self.db) as conn:
            return (
                conn.execute("SELECT * FROM rv_orders ORDER BY id").fetchall(),
                conn.execute("SELECT * FROM rv_pairs ORDER BY a, b").fetchall(),
            )


@unittest.skipUnless(PG_DSN, "AURIGASQL_TEST_PG_ADMIN_DSN not set")
class PostgresRevertTests(RevertCases, unittest.TestCase):
    txn_cls = _PgTxn

    def setUp(self):
        import psycopg

        self.conn = psycopg.connect(PG_DSN, autocommit=True)
        self.addCleanup(self.conn.close)
        self.conn.execute("DROP TABLE IF EXISTS rv_orders, rv_pairs")
        self.addCleanup(lambda: self.conn.execute("DROP TABLE IF EXISTS rv_orders, rv_pairs"))
        self.conn.execute(
            "CREATE TABLE rv_orders (id SERIAL PRIMARY KEY, status TEXT, amount NUMERIC(10,2), "
            "shipped_at TIMESTAMP NULL, note TEXT NULL, x DOUBLE PRECISION)"
        )
        self.conn.execute("CREATE TABLE rv_pairs (a INTEGER, b INTEGER, v TEXT, PRIMARY KEY (a, b))")
        for sql in SEED_SQL:
            self.conn.execute(sql)
        self.conn.execute("SELECT setval('rv_orders_id_seq', 3)")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = DataSource(id="s-pg", source_group="g", engine="postgres", display_name="s", ready=True, dsn=PG_DSN)
        self.log = WriteLog(Path(tmp.name) / "log.json")
        self.adapter = PostgresWriteAdapter(PG_DSN)
        self.service = WriteService(self.source, self.adapter, self.log)

    def run_sql(self, sql):
        self.conn.execute(sql)

    def snapshot(self):
        return (
            self.conn.execute("SELECT * FROM rv_orders ORDER BY id").fetchall(),
            self.conn.execute("SELECT * FROM rv_pairs ORDER BY a, b").fetchall(),
        )


if __name__ == "__main__":
    unittest.main()
