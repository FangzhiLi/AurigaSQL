import unittest

from data.writes.guard import WriteRejected, WriteStatement, parse_write_statement


class GuardTests(unittest.TestCase):
    def test_accepts_the_three_kinds(self):
        self.assertEqual(
            parse_write_statement("UPDATE orders SET status='x' WHERE id=1", "sqlite"),
            WriteStatement("update", "orders", ("status",), "UPDATE orders SET status='x' WHERE id=1"),
        )
        self.assertEqual(
            parse_write_statement("insert into orders (id, status) values (9, 'a');", "postgres").set_columns,
            ("id", "status"),
        )
        self.assertEqual(
            parse_write_statement('-- tidy\nDELETE FROM "orders" WHERE id = 3', "postgres").kind,
            "delete",
        )

    def test_rejects_insert_select(self):
        for sql in [
            "INSERT INTO orders (status) SELECT status FROM orders",
            "INSERT INTO orders SELECT * FROM orders",
        ]:
            for dialect in ("sqlite", "postgres"):
                with self.assertRaisesRegex(WriteRejected, "INSERT ... SELECT"):
                    parse_write_statement(sql, dialect)

    def test_rejection_categories(self):
        for sql in ["DROP TABLE orders", "INSERT INTO orders SELECT * FROM orders", "SELECT 1; SELECT 2"]:
            with self.assertRaises(WriteRejected) as ctx:
                parse_write_statement(sql, "sqlite")
            self.assertEqual(ctx.exception.category, "unsupported", sql)

    def test_quoted_table_keeps_case(self):
        self.assertEqual(parse_write_statement('DELETE FROM "Orders" WHERE id=1', "postgres").table, "Orders")
        self.assertEqual(parse_write_statement("DELETE FROM Orders WHERE id=1", "postgres").table, "orders")

    def test_rejects_ddl_multi_statement_and_other_tables(self):
        for sql in [
            "DROP TABLE orders",
            "TRUNCATE orders",
            "ALTER TABLE orders ADD c INT",
            "UPDATE orders SET a=1; DELETE FROM orders",
            "UPDATE orders SET a=(SELECT max(x) FROM other)",
            "DELETE FROM orders USING other WHERE orders.id=other.id",
            "INSERT INTO orders SELECT * FROM other",
            "SELECT 1",
            "",
        ]:
            with self.assertRaises(WriteRejected, msg=sql):
                parse_write_statement(sql, "postgres")

    def test_tuple_form_update_lists_each_column(self):
        got = parse_write_statement("UPDATE orders SET (a,b)=(1,2) WHERE id=1", "postgres")
        self.assertEqual(got.set_columns, ("a", "b"))

    def test_rejects_qualified_tables(self):
        for sql in ["UPDATE other.orders SET a=1", "DELETE FROM main.orders WHERE id=1",
                    "INSERT INTO s.orders (a) VALUES (1)"]:
            with self.assertRaises(WriteRejected, msg=sql):
                parse_write_statement(sql, "postgres")

    def test_trailing_semicolon_and_comment_is_one_statement(self):
        for sql in ["UPDATE orders SET a=1; -- done", "UPDATE orders SET a=1;;", "UPDATE orders SET a=1; /* x */"]:
            self.assertEqual(parse_write_statement(sql, "postgres").kind, "update", sql)

    def test_rejects_upserts(self):
        cases = [
            ("INSERT INTO t (a) VALUES (1) ON CONFLICT DO NOTHING", "postgres"),
            ("INSERT INTO t (a) VALUES (1) ON CONFLICT (a) DO UPDATE SET a=2", "postgres"),
            ("INSERT INTO t (a) VALUES (1) ON CONFLICT DO NOTHING", "sqlite"),
            ("INSERT OR REPLACE INTO t (a) VALUES (1)", "sqlite"),
            ("INSERT OR IGNORE INTO t (a) VALUES (1)", "sqlite"),
            ("REPLACE INTO t (a) VALUES (1)", "sqlite"),
        ]
        for sql, dialect in cases:
            with self.assertRaises(WriteRejected, msg=sql):
                parse_write_statement(sql, dialect)


class DuckDbGuardTests(unittest.TestCase):
    def test_duckdb_dialect(self):
        stmt = parse_write_statement("UPDATE orders SET status = 'x' WHERE id = 1", "duckdb")
        self.assertEqual((stmt.kind, stmt.table, stmt.set_columns), ("update", "orders", ("status",)))
        for sql in (
            "INSERT OR REPLACE INTO orders VALUES (1, 'x')",
            "INSERT INTO orders VALUES (1, 'x') ON CONFLICT DO NOTHING",
            "UPDATE orders SET status = o.status FROM other o WHERE o.id = orders.id",
        ):
            with self.subTest(sql=sql), self.assertRaises(WriteRejected):
                parse_write_statement(sql, "duckdb")


if __name__ == "__main__":
    unittest.main()
