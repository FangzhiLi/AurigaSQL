import os
import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from data.models import DataSource
from data.writes.adapters import (
    PostgresWriteAdapter,
    SqliteWriteAdapter,
    adapter_for,
    decode_value,
    encode_value,
)
from data.writes.guard import WriteRejected, parse_write_statement

PG_DSN = os.environ.get("AURIGASQL_TEST_PG_ADMIN_DSN")

ROWS_SQL = [
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (1, 'pending', 10.00, NULL, NULL)",
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (2, 'pending', 20.50, NULL, 'a')",
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (3, 'shipped', 5.25, '2024-01-02 03:04:05', NULL)",
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (4, 'shipped', 12.50, '2024-03-01 10:30:00', NULL)",
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (5, 'done', 99.99, '2024-05-06 07:08:09', 'z')",
]


def parse(sql):
    return parse_write_statement(sql, "sqlite")


class AdapterCases:
    """Shared behaviour; subclasses provide adapter, row access and trigger_count."""

    def status_of(self, row_id):
        return self.row(row_id)[1]

    def test_preview_captures_rows_and_leaves_data_untouched(self):
        ch = self.adapter.run_captured(parse("UPDATE orders SET status='cancelled' WHERE id IN (1,2)"), commit=False)
        self.assertEqual(sorted(c.before["id"] for c in ch), [1, 2])
        self.assertEqual({c.after["status"] for c in ch}, {"cancelled"})
        self.assertEqual({c.op for c in ch}, {"update"})
        self.assertEqual(self.status_of(1), "pending")
        self.assertEqual(self.trigger_count(), 0)

    def test_commit_applies_and_leaves_no_triggers(self):
        ch = self.adapter.run_captured(parse("DELETE FROM orders WHERE id=3;"), commit=True)
        self.assertEqual([(c.op, c.after, c.before["id"]) for c in ch], [("delete", None, 3)])
        self.assertIsNone(self.row(3))
        self.assertEqual(self.trigger_count(), 0)

    def test_insert_is_captured(self):
        ch = self.adapter.run_captured(
            parse("INSERT INTO orders (id, status) VALUES (9, 'new') -- trailing comment"), commit=True
        )
        self.assertEqual([(c.op, c.before, c.after["id"], c.after["note"]) for c in ch], [("insert", None, 9, None)])
        self.assertIsNotNone(self.row(9))

    def test_commit_verify_failure_rolls_back(self):
        def boom(changes):
            raise RuntimeError("no")

        with self.assertRaises(RuntimeError):
            self.adapter.run_captured(parse("DELETE FROM orders WHERE id=3"), commit=True, verify=boom)
        self.assertIsNotNone(self.row(3))
        self.assertEqual(self.trigger_count(), 0)

    def test_verify_sees_captured_changes(self):
        seen = []
        self.adapter.run_captured(parse("DELETE FROM orders WHERE id<=2"), commit=False, verify=seen.append)
        self.assertEqual(sorted(c.before["id"] for c in seen[0]), [1, 2])

    def test_statement_error_rolls_back(self):
        with self.assertRaises(Exception):
            self.adapter.run_captured(parse("UPDATE orders SET nope=1"), commit=True)
        self.assertEqual(self.trigger_count(), 0)
        self.assertEqual(self.status_of(1), "pending")

    def test_values_round_trip_exactly(self):
        original = self.original_row(4)
        ch = self.adapter.run_captured(parse("UPDATE orders SET note='it''s', amount=1 WHERE id=4"), commit=True)
        self.assertEqual(self.row(4)[4], "it's")
        with self.adapter.transaction() as tx:
            tx.update("orders", ["id"], [{k: decode_value(v) for k, v in ch[0].before.items()}])
        self.assertEqual(self.row(4), original)

    def test_primary_key(self):
        self.assertEqual(self.adapter.primary_key("orders"), ["id"])

    def test_transaction_fetch_delete_insert_update(self):
        with self.adapter.transaction() as tx:
            got = tx.fetch("orders", ["id"], [(1,), (42,)])
            self.assertEqual(got[(1,)]["status"], "pending")
            self.assertIsNone(got[(42,)])
            tx.delete("orders", ["id"], [(1,), (2,)])
            tx.insert("orders", [{"id": 50, "status": "back", "amount": Decimal("1.50"), "note": "n"}])
            tx.update("orders", ["id"], [{"id": 5, "status": "changed"}])
        self.assertIsNone(self.row(1))
        self.assertIsNone(self.row(2))
        self.assertEqual(self.status_of(50), "back")
        self.assertEqual(self.status_of(5), "changed")

    def test_transaction_rolls_back_on_exception(self):
        with self.assertRaises(RuntimeError):
            with self.adapter.transaction() as tx:
                tx.delete("orders", ["id"], [(1,)])
                raise RuntimeError("stop")
        self.assertIsNotNone(self.row(1))

    def test_values_are_bound_not_interpolated(self):
        evil = "x'); DROP TABLE orders; --"
        with self.adapter.transaction() as tx:
            tx.insert("orders", [{"id": 60, "status": evil}])
        self.assertEqual(self.status_of(60), evil)


class SqliteAdapterTests(AdapterCases, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "t.db")
        conn = sqlite3.connect(self.path)
        conn.execute(
            "CREATE TABLE orders (id INTEGER PRIMARY KEY, status TEXT, amount NUMERIC(10,2), "
            "shipped_at TIMESTAMP NULL, note TEXT NULL)"
        )
        for sql in ROWS_SQL:
            conn.execute(sql)
        conn.commit()
        conn.close()
        self.adapter = SqliteWriteAdapter(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def _query(self, sql):
        conn = sqlite3.connect(self.path)
        try:
            return conn.execute(sql).fetchone()
        finally:
            conn.close()

    def row(self, row_id):
        return self._query(f"SELECT * FROM orders WHERE id={row_id}")

    original_row = row

    def trigger_count(self):
        return self._query("SELECT count(*) FROM sqlite_master WHERE type='trigger'")[0]

    def test_blob_values_are_rejected(self):
        conn = sqlite3.connect(self.path)
        conn.execute("CREATE TABLE blobs (id INTEGER PRIMARY KEY, data BLOB)")
        conn.execute("INSERT INTO blobs VALUES (1, x'00ff')")
        conn.commit()
        conn.close()
        with self.assertRaises(WriteRejected):
            self.adapter.run_captured(parse("UPDATE blobs SET id=2 WHERE id=1"), commit=True)
        self.assertEqual(self._query("SELECT id FROM blobs")[0], 1)

    def test_adapter_for_sqlite(self):
        source = DataSource(id="s", source_group="g", engine="sqlite", display_name="s", ready=True, db_path=self.path)
        self.assertIsInstance(adapter_for(source), SqliteWriteAdapter)


@unittest.skipUnless(PG_DSN, "AURIGASQL_TEST_PG_ADMIN_DSN not set")
class PostgresAdapterTests(AdapterCases, unittest.TestCase):
    def setUp(self):
        import psycopg

        self.psycopg = psycopg
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS orders")
            conn.execute(
                "CREATE TABLE orders (id SERIAL PRIMARY KEY, status TEXT, amount NUMERIC(10,2), "
                "shipped_at TIMESTAMP NULL, note TEXT NULL)"
            )
            for sql in ROWS_SQL:
                conn.execute(sql)
        self.adapter = PostgresWriteAdapter(PG_DSN)

    def tearDown(self):
        with self.psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS orders")

    def _query(self, sql):
        with self.psycopg.connect(PG_DSN) as conn:
            return conn.execute(sql).fetchone()

    def row(self, row_id):
        return self._query(f"SELECT * FROM orders WHERE id={row_id}")

    original_row = row

    def trigger_count(self):
        return self._query(
            "SELECT (SELECT count(*) FROM pg_trigger WHERE tgrelid='orders'::regclass AND NOT tgisinternal)"
            " + (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace"
            " WHERE n.nspname LIKE 'pg_temp%' AND p.proname LIKE '_aw%')"
        )[0]

    def test_types_decode_from_catalog(self):
        ch = self.adapter.run_captured(parse("UPDATE orders SET status='x' WHERE id=4"), commit=False)
        before = ch[0].before
        self.assertEqual(before["amount"], {"$decimal": "12.50"})
        self.assertEqual(before["shipped_at"], {"$ts": "2024-03-01T10:30:00"})
        self.assertIsNone(before["note"])
        self.assertEqual(decode_value(before["amount"]), Decimal("12.50"))

    def test_adapter_for_postgres(self):
        source = DataSource(
            id="p", source_group="g", engine="postgres", display_name="p", ready=True, dsn=PG_DSN
        )
        self.assertIsInstance(adapter_for(source), PostgresWriteAdapter)


class ValueCodecTests(unittest.TestCase):
    def test_round_trip(self):
        for v in [
            Decimal("1.50"),
            datetime(2024, 1, 2, 3, 4, 5),
            date(2024, 1, 2),
            "s",
            3,
            None,
            [Decimal("2.0")],
            {"a": datetime(2024, 1, 2, 3, 4, 5)},
        ]:
            self.assertEqual(decode_value(encode_value(v)), v)
        self.assertEqual(encode_value(Decimal("1.50")), {"$decimal": "1.50"})
        self.assertEqual(encode_value(datetime(2024, 1, 2, 3, 4, 5)), {"$ts": "2024-01-02T03:04:05"})

    def test_bytes_rejected(self):
        with self.assertRaises(WriteRejected):
            encode_value(b"\x00")

    def test_adapter_for_unsupported_engine(self):
        source = DataSource(id="m", source_group="g", engine="mysql", display_name="m", ready=True)
        with self.assertRaises(WriteRejected):
            adapter_for(source)


if __name__ == "__main__":
    unittest.main()
