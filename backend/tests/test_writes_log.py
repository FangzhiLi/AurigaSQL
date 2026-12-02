import tempfile
import threading
import unittest
from pathlib import Path

from data.writes.adapters import RowChange
from data.writes.log import WriteLog, WriteLogCorrupt, WriteRecord, write_log_for


def make(log, task="t1", status="pending", applied_at=None, wid=None):
    return WriteRecord(
        id=wid or log.next_write_id(), source_id="s", task_id=task, turn=1, table="orders",
        kind="update", sql="UPDATE orders SET x=1", pk=["id"],
        preview=[RowChange("update", {"id": 1, "p": {"$decimal": "1.5"}}, {"id": 1, "p": {"$decimal": "2"}})],
        changes=[], status=status, created_at=1.0, applied_at=applied_at,
    )


class WriteLogTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "logs" / "s.json"

    def test_ids_persist_across_reload(self):
        log = WriteLog(self.path)
        self.assertEqual(log.next_write_id(), "W1")
        self.assertEqual(log.next_write_id(), "W2")
        self.assertEqual(log.next_revert_id(), "R1")
        rec = make(log, status="applied", applied_at=2.0)
        log.add(rec)
        again = WriteLog(self.path)
        self.assertEqual(again.next_write_id(), "W4")
        self.assertEqual(again.next_revert_id(), "R2")
        self.assertEqual(again.get(rec.id), rec)

    def test_pending_records_are_discarded_when_loaded_from_disk(self):
        # No one can be waiting on a pending write after the process (re)starts.
        log = WriteLog(self.path)
        pending, applied = make(log), make(log, status="applied", applied_at=2.0)
        log.add(pending)
        log.add(applied)
        again = WriteLog(self.path)
        self.assertEqual(again.get(pending.id).status, "discarded")
        self.assertEqual(again.get(applied.id).status, "applied")
        self.assertIn('"discarded"', self.path.read_text())  # persisted, not only in memory

    def test_get_missing_raises_key_error(self):
        with self.assertRaises(KeyError):
            WriteLog(self.path).get("W9")

    def test_update_persists(self):
        log = WriteLog(self.path)
        rec = make(log)
        log.add(rec)
        rec.status = "applied"
        rec.applied_at = 5.0
        log.update(rec)
        self.assertEqual(WriteLog(self.path).get(rec.id).status, "applied")

    def test_for_task_filters(self):
        log = WriteLog(self.path)
        a, b = make(log, "t1"), make(log, "t2")
        log.add(a)
        log.add(b)
        self.assertEqual([r.id for r in log.for_task("t1")], [a.id])

    def test_applied_after_filters_and_orders(self):
        log = WriteLog(self.path)
        late = make(log, status="applied", applied_at=30.0)
        early = make(log, status="applied", applied_at=20.0)
        old = make(log, status="applied", applied_at=5.0)
        for status in ("pending", "discarded", "reverted"):
            log.add(make(log, status=status, applied_at=40.0))
        for r in (late, early, old):
            log.add(r)
        self.assertEqual([r.id for r in log.applied_after(10.0)], [early.id, late.id])

    def test_reverts_recorded(self):
        log = WriteLog(self.path)
        log.add_revert("R1", ["W1", "W2"], 9.0)
        self.assertEqual(WriteLog(self.path).reverts(), [{"id": "R1", "write_ids": ["W1", "W2"], "at": 9.0}])

    def test_corrupt_file_raises(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json")
        with self.assertRaises(WriteLogCorrupt):
            WriteLog(self.path)
        self.assertEqual(self.path.read_text(), "{not json")

    def test_write_log_for_is_shared_and_safe_named(self):
        base = Path(self._tmp.name)
        a = write_log_for("test-write:sqlite", base_dir=base)
        self.assertIs(a, write_log_for("test-write:sqlite", base_dir=base))
        a.add(make(a))
        files = list((base / "write_logs").glob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertNotIn(":", files[0].name)

    def test_concurrent_id_allocation_unique(self):
        log = WriteLog(self.path)
        out = []
        def work():
            for _ in range(20):
                out.append(log.next_write_id())
        ts = [threading.Thread(target=work) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(set(out)), 160)

    def test_mark_reset_keeps_ids_counting(self):
        log = WriteLog(self.path)
        w1 = make(log, status="applied", applied_at=2.0)
        w2 = make(log, status="reverted")
        w3 = make(log, status="discarded")
        for rec in (w1, w2, w3):
            log.add(rec)
        self.assertEqual(log.active_count(), 1)
        self.assertEqual(log.mark_reset(), ["W1"])
        self.assertEqual([log.get(w).status for w in ("W1", "W2", "W3")], ["reset", "reverted", "discarded"])
        self.assertEqual(log.active_count(), 0)
        self.assertEqual(log.mark_reset(), [])
        again = WriteLog(self.path)
        self.assertEqual(again.get("W1").status, "reset")
        self.assertEqual(again.next_write_id(), "W4")

    def test_mark_reset_orders_by_number(self):
        log = WriteLog(self.path)
        for _ in range(10):
            log.add(make(log, status="applied", applied_at=2.0))
        self.assertEqual(log.mark_reset(), [f"W{i}" for i in range(1, 11)])


if __name__ == "__main__":
    unittest.main()
