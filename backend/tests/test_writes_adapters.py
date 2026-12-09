import os
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from data.models import DataSource
from unittest import mock

from data.writes import adapters as adapters_mod
from data.writes.adapters import (
    DuckdbWriteAdapter,
    PostgresWriteAdapter,
    SqliteWriteAdapter,
    adapter_for,
    decode_value,
    encode_value,
)
from data.writes.guard import WriteRejected, WriteStatement, parse_write_statement

PG_DSN = os.environ.get("AURIGASQL_TEST_PG_ADMIN_DSN")

ROWS_SQL = [
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (1, 'pending', 10.00, NULL, NULL)",
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (2, 'pending', 20.50, NULL, 'a')",
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (3, 'shipped', 5.25, '2024-01-02 03:04:05', NULL)",
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (4, 'shipped', 12.50, '2024-03-01 10:30:00', NULL)",
    "INSERT INTO orders (id, status, amount, shipped_at, note) VALUES (5, 'done', 99.99, '2024-05-06 07:08:09', 'z')",
]




class AdapterCases:
    """Shared behaviour; subclasses provide adapter, row access and trigger_count."""

    dialect = "sqlite"

    def parse(self, sql):
        return parse_write_statement(sql, self.dialect)

    def status_of(self, row_id):
        return self.row(row_id)[1]

    def test_preview_captures_rows_and_leaves_data_untouched(self):
        ch = self.adapter.run_captured(self.parse("UPDATE orders SET status='cancelled' WHERE id IN (1,2)"), commit=False)
        self.assertEqual(sorted(c.before["id"] for c in ch), [1, 2])
        self.assertEqual({c.after["status"] for c in ch}, {"cancelled"})
        self.assertEqual({c.op for c in ch}, {"update"})
        self.assertEqual(self.status_of(1), "pending")
        self.assertEqual(self.trigger_count(), 0)

    def test_commit_applies_and_leaves_no_triggers(self):
        ch = self.adapter.run_captured(self.parse("DELETE FROM orders WHERE id=3;"), commit=True)
        self.assertEqual([(c.op, c.after, c.before["id"]) for c in ch], [("delete", None, 3)])
        self.assertIsNone(self.row(3))
        self.assertEqual(self.trigger_count(), 0)

    def test_insert_is_captured(self):
        ch = self.adapter.run_captured(
            self.parse("INSERT INTO orders (id, status) VALUES (9, 'new') -- trailing comment"), commit=True
        )
        self.assertEqual([(c.op, c.before, c.after["id"], c.after["note"]) for c in ch], [("insert", None, 9, None)])
        self.assertIsNotNone(self.row(9))

    def test_commit_verify_failure_rolls_back(self):
        def boom(changes):
            raise RuntimeError("no")

        with self.assertRaises(RuntimeError):
            self.adapter.run_captured(self.parse("DELETE FROM orders WHERE id=3"), commit=True, verify=boom)
        self.assertIsNotNone(self.row(3))
        self.assertEqual(self.trigger_count(), 0)

    def test_verify_sees_captured_changes(self):
        seen = []
        self.adapter.run_captured(self.parse("DELETE FROM orders WHERE id<=2"), commit=False, verify=seen.append)
        self.assertEqual(sorted(c.before["id"] for c in seen[0]), [1, 2])

    def test_statement_error_rolls_back(self):
        with self.assertRaises(Exception):
            self.adapter.run_captured(self.parse("UPDATE orders SET nope=1"), commit=True)
        self.assertEqual(self.trigger_count(), 0)
        self.assertEqual(self.status_of(1), "pending")

    def test_values_round_trip_exactly(self):
        original = self.original_row(4)
        ch = self.adapter.run_captured(self.parse("UPDATE orders SET note='it''s', amount=1 WHERE id=4"), commit=True)
        self.assertEqual(self.row(4)[4], "it's")
        with self.adapter.transaction() as tx:
            tx.update("orders", ["id"], [{k: decode_value(v) for k, v in ch[0].before.items()}])
        self.assertEqual(self.row(4), original)

    def test_primary_key(self):
        self.assertEqual(self.adapter.primary_key("orders"), ["id"])

    def test_multiple_statements_are_refused_even_past_the_guard(self):
        sql = "UPDATE orders SET status='x' WHERE id=1; UPDATE orders SET status='y' WHERE id=2"
        with self.assertRaises(Exception):
            self.adapter.run_captured(WriteStatement("update", "orders", ("status",), sql), commit=True)
        self.assertEqual((self.status_of(1), self.status_of(2)), ("pending", "pending"))
        self.assertEqual(self.trigger_count(), 0)

    def test_percent_sign_in_sql_is_literal(self):
        self.adapter.run_captured(self.parse("UPDATE orders SET note='50%' WHERE id=1 AND status LIKE 'pend%'"), commit=True)
        self.assertEqual(self.row(1)[4], "50%")

    def test_slow_write_hits_the_statement_timeout(self):
        stmt = WriteStatement("update", "orders", ("note",), self.slow_update_sql)
        with mock.patch.object(adapters_mod, "WRITE_TIMEOUT_SECS", 0.2):
            with self.assertRaises(Exception) as ctx:
                self.adapter.run_captured(stmt, commit=True)
        self.assertRegex(str(ctx.exception).lower(), "interrupt|timeout")
        self.assertIsNone(self.row(1)[4])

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


    # ---- precision, supported types, side-effect guard ----

    def test_real_precision_round_trips_and_capture_matches_fetch(self):
        self.ddl("CREATE TABLE measures (id INTEGER PRIMARY KEY, x DOUBLE PRECISION)")
        self.ddl("INSERT INTO measures VALUES (1, 0.1)")
        ch = self.adapter.run_captured(self.parse("UPDATE measures SET x = x + 0.2 WHERE id=1"), commit=True)
        self.assertEqual(ch[0].after["x"], 0.1 + 0.2)
        self.assertEqual(ch[0].before["x"], 0.1)
        with self.adapter.transaction() as tx:
            self.assertEqual(tx.fetch("measures", ["id"], [(1,)])[(1,)], ch[0].after)
            tx.update("measures", ["id"], [{k: decode_value(v) for k, v in ch[0].before.items()}])
        self.assertEqual(self._query("SELECT x FROM measures")[0], 0.1)

    def test_captured_after_equals_fetch(self):
        ch = self.adapter.run_captured(self.parse("UPDATE orders SET note='n' WHERE id=4"), commit=True)
        with self.adapter.transaction() as tx:
            self.assertEqual(tx.fetch("orders", ["id"], [(4,)])[(4,)], ch[0].after)

    def test_fetch_keys_are_the_callers_originals(self):
        key = [4]
        with self.adapter.transaction() as tx:
            got = tx.fetch("orders", ["id"], [tuple(key)])
        self.assertEqual(list(got), [(4,)])

    def test_check_table_passes_for_plain_table(self):
        self.adapter.check_table("orders")

    def test_check_table_missing_table(self):
        with self.assertRaises(WriteRejected):
            self.adapter.check_table("nope")

    def test_check_table_rejects_generated_columns(self):
        self.ddl("CREATE TABLE gen_t (id INTEGER PRIMARY KEY, a INTEGER, g INTEGER GENERATED ALWAYS AS (a * 2) STORED)")
        with self.assertRaises(WriteRejected):
            self.adapter.check_table("gen_t")

    def test_check_table_rejects_user_triggers(self):
        self.ddl("CREATE TABLE trg_t (id INTEGER PRIMARY KEY, a INTEGER)")
        self.add_user_trigger("trg_t")
        with self.assertRaises(WriteRejected):
            self.adapter.check_table("trg_t")

    def test_check_table_rejects_side_effect_foreign_keys(self):
        for action in ("ON DELETE CASCADE", "ON UPDATE CASCADE", "ON DELETE SET NULL", "ON DELETE SET DEFAULT"):
            with self.subTest(action=action):
                self.ddl("DROP TABLE IF EXISTS fk_child")
                self.ddl("DROP TABLE IF EXISTS fk_parent")
                self.ddl("CREATE TABLE fk_parent (id INTEGER PRIMARY KEY)")
                self.ddl(f"CREATE TABLE fk_child (id INTEGER PRIMARY KEY, pid INTEGER DEFAULT 1 REFERENCES fk_parent(id) {action})")
                with self.assertRaises(WriteRejected):
                    self.adapter.check_table("fk_parent")
                with self.assertRaises(WriteRejected):
                    self.adapter.run_captured(self.parse("DELETE FROM fk_parent WHERE id=1"), commit=True)

    def test_check_table_allows_plain_foreign_keys(self):
        self.ddl("CREATE TABLE fk_parent (id INTEGER PRIMARY KEY)")
        self.ddl("CREATE TABLE fk_child (id INTEGER PRIMARY KEY, pid INTEGER REFERENCES fk_parent(id) ON DELETE RESTRICT)")
        self.adapter.check_table("fk_parent")
        self.adapter.check_table("fk_child")

    def test_run_captured_checks_table_first(self):
        self.ddl("CREATE TABLE trg_t (id INTEGER PRIMARY KEY, a INTEGER)")
        self.add_user_trigger("trg_t")
        with self.assertRaises(WriteRejected):
            self.adapter.run_captured(self.parse("INSERT INTO trg_t (id, a) VALUES (1, 1)"), commit=True)
        self.assertIsNone(self._query("SELECT * FROM trg_t"))

    def test_failed_rollback_does_not_mask_original_error(self):
        def boom(changes):
            raise RuntimeError("original")

        self.break_rollback()
        with self.assertRaises(RuntimeError) as ctx:
            self.adapter.run_captured(self.parse("DELETE FROM orders WHERE id=3"), commit=False, verify=boom)
        self.assertEqual(str(ctx.exception), "original")


class SqliteAdapterTests(AdapterCases, unittest.TestCase):
    slow_update_sql = (
        "UPDATE orders SET note = (WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c "
        "WHERE x < 500000000) SELECT count(*) FROM c) WHERE id = 1"
    )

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

    def ddl(self, sql):
        conn = sqlite3.connect(self.path)
        try:
            conn.execute(sql)
            conn.commit()
        finally:
            conn.close()

    def add_user_trigger(self, table):
        self.ddl(f"CREATE TRIGGER user_trg AFTER INSERT ON {table} BEGIN SELECT 1; END")

    def break_rollback(self):
        # A connection whose ROLLBACK fails: wrap _connect to hand back a proxy.
        real = self.adapter._connect

        class Proxy:
            def __init__(self, conn):
                self._c = conn

            def execute(self, sql, *a):
                if sql == "ROLLBACK":
                    raise sqlite3.OperationalError("rollback failed")
                return self._c.execute(sql, *a)

            def __getattr__(self, name):
                return getattr(self._c, name)

        self.adapter._connect = lambda: Proxy(real())

    def test_only_integer_real_text_null_values(self):
        self.ddl("CREATE TABLE odd (id INTEGER PRIMARY KEY, v)")
        self.ddl("INSERT INTO odd VALUES (1, 'a'), (2, 2), (3, 2.5), (4, NULL)")
        ch = self.adapter.run_captured(self.parse("UPDATE odd SET id = id + 10"), commit=False)
        self.assertEqual(sorted((c.after["v"] for c in ch if c.after["v"] is not None), key=repr), ["a", 2, 2.5])

    def test_real_precision_via_sqlite_arithmetic(self):
        self.ddl("CREATE TABLE r (id INTEGER PRIMARY KEY, x REAL)")
        self.ddl("INSERT INTO r VALUES (1, 0.1)")
        ch = self.adapter.run_captured(self.parse("UPDATE r SET x = x + 0.2"), commit=False)
        self.assertEqual(ch[0].after["x"], 0.30000000000000004)

    def test_large_key_lists_stay_under_variable_limit(self):
        self.ddl("CREATE TABLE multi (a INTEGER, b INTEGER, PRIMARY KEY (a, b))")
        keys = [(i, i) for i in range(1500)]
        with self.adapter.transaction() as tx:
            tx.insert("multi", [{"a": a, "b": b} for a, b in keys])
            self.assertEqual(sum(v is not None for v in tx.fetch("multi", ["a", "b"], keys).values()), 1500)
            tx.delete("multi", ["a", "b"], keys)
        self.assertEqual(self._query("SELECT count(*) FROM multi")[0], 0)

    def test_blob_values_are_rejected(self):
        conn = sqlite3.connect(self.path)
        conn.execute("CREATE TABLE blobs (id INTEGER PRIMARY KEY, data BLOB)")
        conn.execute("INSERT INTO blobs VALUES (1, x'00ff')")
        conn.commit()
        conn.close()
        with self.assertRaises(WriteRejected):
            self.adapter.run_captured(self.parse("UPDATE blobs SET id=2 WHERE id=1"), commit=True)
        self.assertEqual(self._query("SELECT id FROM blobs")[0], 1)

    def test_adapter_for_sqlite(self):
        source = DataSource(id="s", source_group="g", engine="sqlite", display_name="s", ready=True, db_path=self.path)
        self.assertIsInstance(adapter_for(source), SqliteWriteAdapter)


class DuckdbAdapterTests(AdapterCases, unittest.TestCase):
    dialect = "duckdb"
    slow_update_sql = "UPDATE orders SET note = (SELECT count(*)::VARCHAR FROM range(100000000000)) WHERE id = 1"

    def setUp(self):
        import duckdb

        self.duckdb = duckdb
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "t.duckdb")
        with duckdb.connect(self.path) as conn:
            conn.execute(
                "CREATE TABLE orders (id INTEGER PRIMARY KEY, status VARCHAR, amount DECIMAL(10,2), "
                "shipped_at TIMESTAMP, note VARCHAR)"
            )
            for sql in ROWS_SQL:
                conn.execute(sql)
        self.adapter = DuckdbWriteAdapter(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_connections_run_single_threaded(self):
        with self.adapter._transaction() as conn:
            self.assertEqual(conn.execute("SELECT current_setting('threads')").fetchone()[0], 1)

    def _query(self, sql):
        with self.duckdb.connect(self.path, read_only=True) as conn:
            return conn.execute(sql).fetchone()

    def _query_all(self, sql):
        with self.duckdb.connect(self.path, read_only=True) as conn:
            return conn.execute(sql).fetchall()

    def row(self, row_id):
        return self._query(f"SELECT * FROM orders WHERE id={row_id}")

    original_row = row

    def trigger_count(self):
        return 0  # DuckDB has no triggers; capture uses RETURNING

    def ddl(self, sql):
        with self.duckdb.connect(self.path) as conn:
            conn.execute(sql)

    def add_user_trigger(self, table):
        raise unittest.SkipTest("DuckDB has no triggers")

    def break_rollback(self):
        real = self.adapter._connect

        class Proxy:
            def __init__(self, conn):
                self._c = conn

            def execute(self, sql, *a):
                if sql == "ROLLBACK":
                    raise RuntimeError("rollback failed")
                return self._c.execute(sql, *a)

            def __getattr__(self, name):
                return getattr(self._c, name)

        self.adapter._connect = lambda: Proxy(real())

    # DuckDB-specific replacements for shared cases that rely on triggers, STORED columns or cascades.

    def test_check_table_rejects_generated_columns(self):
        self.ddl("CREATE TABLE gen_t (id INTEGER PRIMARY KEY, a INTEGER, g INTEGER GENERATED ALWAYS AS (a * 2) VIRTUAL)")
        with self.assertRaises(WriteRejected):
            self.adapter.check_table("gen_t")

    def test_generated_columns_found_without_is_generated(self):
        # DuckDB 1.x's duckdb_columns() has no is_generated; the CREATE statement is read instead.
        self.ddl("CREATE TABLE gen_t (id INTEGER PRIMARY KEY, a INTEGER, g INTEGER AS (a * 2))")
        self.ddl("CREATE TABLE def_t (id INTEGER PRIMARY KEY, a INTEGER DEFAULT 3, d DATE DEFAULT current_date)")
        with self.duckdb.connect(self.path, read_only=True) as conn:
            self.assertTrue(DuckdbWriteAdapter._generated_in_definition(conn, "gen_t"))
            self.assertFalse(DuckdbWriteAdapter._generated_in_definition(conn, "def_t"))
            self.assertFalse(DuckdbWriteAdapter._generated_in_definition(conn, "orders"))

    def test_check_table_rejects_side_effect_foreign_keys(self):
        # DuckDB refuses to declare them at all, so a write can never cascade.
        self.ddl("CREATE TABLE fk_parent (id INTEGER PRIMARY KEY)")
        with self.assertRaises(Exception):
            self.ddl("CREATE TABLE fk_child (id INTEGER PRIMARY KEY, pid INTEGER REFERENCES fk_parent(id) ON DELETE CASCADE)")

    def test_run_captured_checks_table_first(self):
        self.ddl("CREATE TABLE gen_t (id INTEGER PRIMARY KEY, a INTEGER, g INTEGER GENERATED ALWAYS AS (a * 2) VIRTUAL)")
        with self.assertRaises(WriteRejected):
            self.adapter.run_captured(self.parse("INSERT INTO gen_t (id, a) VALUES (1, 1)"), commit=True)
        self.assertIsNone(self._query("SELECT * FROM gen_t"))

    def test_unsupported_column_types_are_rejected(self):
        for typ in ("UUID", "BLOB", "INTEGER[]", "TIMESTAMPTZ", "INTERVAL", "JSON"):
            with self.subTest(typ=typ):
                self.ddl("DROP TABLE IF EXISTS odd")
                self.ddl(f"CREATE TABLE odd (id INTEGER PRIMARY KEY, v {typ})")
                with self.assertRaises(WriteRejected):
                    self.adapter.check_table("odd")

    def test_supported_types_round_trip(self):
        self.ddl(
            "CREATE TABLE typed (id BIGINT PRIMARY KEY, b BOOLEAN, t TINYINT, u UBIGINT, h HUGEINT, "
            "f FLOAT, d DOUBLE, n DECIMAL(18,4), s VARCHAR, dt DATE, ts TIMESTAMP)"
        )
        self.ddl(
            "INSERT INTO typed VALUES (1, true, -3, 18446744073709551615, 170141183460469231731687303715884105727, "
            "0.1, 0.30000000000000004, 12345.6789, 'x', '2024-02-29', '2024-01-02 03:04:05.123456')"
        )
        original = self._query("SELECT * FROM typed")
        ch = self.adapter.run_captured(self.parse("UPDATE typed SET b = false, f = 2, n = 0, s = NULL, dt = NULL, ts = NULL WHERE id = 1"), commit=True)
        with self.adapter.transaction() as tx:
            self.assertEqual(tx.fetch("typed", ["id"], [(1,)])[(1,)], ch[0].after)
            tx.update("typed", ["id"], [{k: decode_value(v) for k, v in ch[0].before.items()}])
        self.assertEqual(self._query("SELECT * FROM typed"), original)

    def test_hugeint_beyond_64_bits_binds_exactly(self):
        # DuckDB 1.x would bind these ints as DOUBLE and round them.
        big, neg = 2**70 + 1, -(2**100) - 3
        self.ddl("CREATE TABLE huge (id HUGEINT PRIMARY KEY, v HUGEINT)")
        self.ddl(f"INSERT INTO huge VALUES ({big}, {neg})")
        ch = self.adapter.run_captured(self.parse(f"DELETE FROM huge WHERE id = {big}"), commit=True)
        with self.adapter.transaction() as tx:
            self.assertEqual(tx.insert("huge", [{k: decode_value(v) for k, v in ch[0].before.items()}]), 1)
            self.assertEqual(tx.fetch("huge", ["id"], [(big,)])[(big,)], ch[0].before)
            self.assertEqual(tx.update("huge", ["id"], [{"id": big, "v": neg - 1}]), 1)
        self.assertEqual(self._query("SELECT * FROM huge"), (big, neg - 1))
        with self.adapter.transaction() as tx:
            self.assertEqual(tx.delete("huge", ["id"], [(big,)]), 1)

    def test_rows_with_infinite_temporal_values_are_refused(self):
        # DuckDB reads infinity as date/datetime.max and would revert it to that finite value.
        self.ddl("CREATE TABLE inf (id INTEGER PRIMARY KEY, d DATE, ts TIMESTAMP, note VARCHAR)")
        self.ddl("INSERT INTO inf VALUES (1, 'infinity', NULL, 'a'), (2, NULL, '-infinity', 'b'), "
                 "(3, '9999-12-31', '9999-12-31 23:59:59.999999', 'c'), (4, NULL, NULL, 'd')")
        original = sorted(self._query_all("SELECT id, isinf(d), isinf(ts), note FROM inf"))
        for sql in ("UPDATE inf SET note = 'x' WHERE id = 1", "UPDATE inf SET note = 'x' WHERE id = 2",
                    "UPDATE inf SET d = 'infinity' WHERE id = 4", "DELETE FROM inf WHERE id <= 2",
                    "INSERT INTO inf VALUES (5, '-infinity', NULL, NULL)"):
            with self.subTest(sql=sql), self.assertRaises(WriteRejected):
                self.adapter.run_captured(self.parse(sql), commit=True)
        self.assertEqual(sorted(self._query_all("SELECT id, isinf(d), isinf(ts), note FROM inf")), original)
        # Finite extremes and NULLs are ordinary values.
        ch = self.adapter.run_captured(self.parse("UPDATE inf SET note = 'y' WHERE id >= 3"), commit=True)
        self.assertEqual(len(ch), 2)
        self.assertNotIn("_aurigasql_infinite", ch[0].before)

    def test_infinity_flag_does_not_clash_with_a_column(self):
        self.ddl('CREATE TABLE clash (id INTEGER PRIMARY KEY, "_aurigasql_infinite" BOOLEAN, d DATE)')
        self.ddl("INSERT INTO clash VALUES (1, true, '2024-01-01')")
        ch = self.adapter.run_captured(self.parse("UPDATE clash SET d = '2024-01-02' WHERE id = 1"), commit=True)
        self.assertEqual(ch[0].before, {"id": 1, "_aurigasql_infinite": True, "d": {"$ts": "2024-01-01"}})

    def test_terminator_followed_by_a_comment(self):
        for sql in ("DELETE FROM orders WHERE id = 1; -- explanation",
                    "DELETE FROM orders WHERE id = 1; /* why */",
                    "DELETE FROM orders WHERE note = 'a;b' -- c\n;; -- d"):
            with self.subTest(sql=sql):
                ch = self.adapter.run_captured(self.parse(sql), commit=False)
                self.assertEqual(len(ch), 1 if "id = 1" in sql else 0)
        ch = self.adapter.run_captured(self.parse("UPDATE orders SET note = 'x' WHERE id = 2; -- why"), commit=False)
        self.assertEqual((ch[0].before["note"], ch[0].after["note"]), ("a", "x"))

    def test_update_of_a_primary_key_column_is_refused(self):
        with self.assertRaises(WriteRejected):
            self.adapter.run_captured(self.parse("UPDATE orders SET id = 10 WHERE id = 1"), commit=True)
        self.assertIsNotNone(self.row(1))

    def test_update_from_is_refused(self):
        sql = "UPDATE orders SET note = 'x' FROM orders AS o2 WHERE orders.id = o2.id"
        with self.assertRaises(WriteRejected):
            self.adapter.run_captured(WriteStatement("update", "orders", ("note",), sql), commit=True)
        self.assertIsNone(self.row(1)[4])

    def test_returning_is_refused(self):
        with self.assertRaises(WriteRejected):
            self.adapter.run_captured(self.parse("DELETE FROM orders WHERE id = 1 RETURNING id"), commit=True)
        self.assertIsNotNone(self.row(1))

    def test_update_with_alias_and_subquery_pairs_rows(self):
        ch = self.adapter.run_captured(
            self.parse("UPDATE orders AS o SET status = 'x' WHERE o.id IN (SELECT id FROM orders WHERE amount > 15)"),
            commit=False,
        )
        self.assertEqual(sorted((c.before["id"], c.before["status"], c.after["status"]) for c in ch),
                         [(2, "pending", "x"), (5, "done", "x")])

    def test_nondeterministic_where_is_refused(self):
        with mock.patch.object(adapters_mod, "_duckdb_rows", side_effect=[[], [{"id": 1}]]):
            with self.assertRaises(WriteRejected):
                self.adapter.run_captured(self.parse("UPDATE orders SET note = 'x' WHERE random() < 0.5"), commit=True)
        self.assertIsNone(self.row(1)[4])

    def test_missing_file_is_not_created(self):
        gone = str(Path(self.tmp.name) / "gone.duckdb")
        with self.assertRaises(WriteRejected):
            DuckdbWriteAdapter(gone).check_table("orders")
        self.assertFalse(Path(gone).exists())

    def test_waits_for_a_read_only_connection_to_close(self):
        import threading

        reader = self.duckdb.connect(self.path, read_only=True)
        threading.Timer(0.3, reader.close).start()
        self.adapter.run_captured(self.parse("UPDATE orders SET note = 'w' WHERE id = 1"), commit=True)
        self.assertEqual(self.row(1)[4], "w")

    def test_adapter_for_duckdb(self):
        source = DataSource(id="d", source_group="g", engine="duckdb", display_name="d", ready=True, db_path=self.path)
        self.assertIsInstance(adapter_for(source), DuckdbWriteAdapter)


@unittest.skipUnless(PG_DSN, "AURIGASQL_TEST_PG_ADMIN_DSN not set")
class PostgresAdapterTests(AdapterCases, unittest.TestCase):
    dialect = "postgres"
    slow_update_sql = "UPDATE orders SET note = (SELECT 'x' FROM pg_sleep(3)) WHERE id = 1"

    def ddl(self, sql):
        with self.psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(sql)

    def add_user_trigger(self, table):
        self.ddl("CREATE FUNCTION aw_user_noop() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NULL; END $$")
        self.ddl(f"CREATE TRIGGER user_trg AFTER INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION aw_user_noop()")

    def break_rollback(self):
        real = self.adapter._connect

        class Proxy:
            def __init__(self, conn):
                self._c = conn

            def __enter__(self):
                self._c.__enter__()
                return self

            def __exit__(self, *exc):
                return self._c.__exit__(*exc)

            def execute(self, *a, **k):
                return self._c.execute(*a, **k)

            def rollback(self):
                raise RuntimeError("rollback failed")

            def __getattr__(self, name):
                return getattr(self._c, name)

        self.adapter._connect = lambda: Proxy(real())

    def test_unsupported_column_types_are_rejected(self):
        for ddl_type, value in [("integer[]", "'{1,2}'"), ("jsonb", "'{\"a\": 1}'"), ("bytea", "'\\x00'"), ("interval", "'1 day'")]:
            with self.subTest(type=ddl_type):
                self.ddl("DROP TABLE IF EXISTS odd")
                self.ddl(f"CREATE TABLE odd (id INTEGER PRIMARY KEY, v {ddl_type})")
                self.ddl(f"INSERT INTO odd VALUES (1, {value})")
                with self.assertRaises(WriteRejected):
                    self.adapter.run_captured(self.parse("UPDATE odd SET id = 2"), commit=True)
                self.assertEqual(self._query("SELECT id FROM odd")[0], 1)

    def test_supported_types_all_capture(self):
        self.ddl("DROP TABLE IF EXISTS typed")
        self.ddl(
            "CREATE TABLE typed (id BIGINT PRIMARY KEY, a SMALLINT, b REAL, c VARCHAR(5), d CHAR(3), e BOOLEAN, "
            "f DATE, g TIMESTAMPTZ, h UUID)"
        )
        self.ddl(
            "INSERT INTO typed VALUES (1, 2, 1.5, 'ab', 'x', true, '2024-01-02', '2024-01-02 03:04:05+00', "
            "'123e4567-e89b-12d3-a456-426614174000')"
        )
        ch = self.adapter.run_captured(self.parse("UPDATE typed SET a = 3"), commit=False)
        with self.adapter.transaction() as tx:
            self.assertEqual(tx.fetch("typed", ["id"], [(1,)])[(1,)]["h"], ch[0].after["h"])
            tx.update("typed", ["id"], [{k: decode_value(v) for k, v in ch[0].before.items()}])

    def test_check_table_rejects_inheritance_and_partitions(self):
        self.ddl("CREATE TABLE inh_parent (id INTEGER PRIMARY KEY)")
        self.ddl("CREATE TABLE inh_kid () INHERITS (inh_parent)")
        with self.assertRaises(WriteRejected):
            self.adapter.check_table("inh_parent")
        self.ddl("CREATE TABLE part_t (id INTEGER, k INTEGER) PARTITION BY RANGE (k)")
        with self.assertRaises(WriteRejected):
            self.adapter.check_table("part_t")

    def setUp(self):
        import psycopg

        self.psycopg = psycopg
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            self._drop_all(conn)
            conn.execute(
                "CREATE TABLE orders (id SERIAL PRIMARY KEY, status TEXT, amount NUMERIC(10,2), "
                "shipped_at TIMESTAMP NULL, note TEXT NULL)"
            )
            for sql in ROWS_SQL:
                conn.execute(sql)
        self.adapter = PostgresWriteAdapter(PG_DSN)

    @staticmethod
    def _drop_all(conn):
        for t in ("fk_child", "fk_parent", "inh_kid", "inh_parent", "part_t", "odd", "typed", "measures", "gen_t", "trg_t", "orders"):
            conn.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
        conn.execute("DROP FUNCTION IF EXISTS aw_user_noop() CASCADE")

    def tearDown(self):
        with self.psycopg.connect(PG_DSN, autocommit=True) as conn:
            self._drop_all(conn)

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
        ch = self.adapter.run_captured(self.parse("UPDATE orders SET status='x' WHERE id=4"), commit=False)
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

    def test_capture_does_not_deadlock_with_external_select_for_update(self):
        ext_locked = threading.Event()
        errors = []
        stmt = self.parse("UPDATE orders SET status='x' WHERE id=2")

        def run_capture():
            ext_locked.wait(5)
            try:
                self.adapter.run_captured(stmt, commit=True)
            except BaseException as exc:  # noqa: BLE001
                errors.append(("capture", exc))

        t = threading.Thread(target=run_capture)
        t.start()
        with self.psycopg.connect(PG_DSN) as ext:
            ext.execute("SELECT * FROM orders WHERE id = 1 FOR UPDATE").fetchall()
            ext_locked.set()
            time.sleep(0.2)
            try:
                ext.execute("UPDATE orders SET status='y' WHERE id = 1")
                ext.commit()
            except BaseException as exc:  # noqa: BLE001
                errors.append(("external", exc))
        t.join(10)
        self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(self.status_of(1), "y")
        self.assertEqual(self.status_of(2), "x")
        self.assertEqual(self.trigger_count(), 0)

    def test_capture_respects_lock_timeout(self):
        with self.psycopg.connect(PG_DSN) as ext:
            ext.execute("SELECT * FROM orders WHERE id = 1 FOR UPDATE").fetchall()
            with mock.patch.object(adapters_mod, "PG_LOCK_TIMEOUT_SECS", 0.2):
                with self.assertRaises(self.psycopg.errors.LockNotAvailable):
                    self.adapter.run_captured(self.parse("UPDATE orders SET status='x' WHERE id=2"), commit=True)
            ext.rollback()
        self.assertEqual(self.status_of(2), "pending")
        self.assertEqual(self.trigger_count(), 0)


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
