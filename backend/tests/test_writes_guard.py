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


if __name__ == "__main__":
    unittest.main()
