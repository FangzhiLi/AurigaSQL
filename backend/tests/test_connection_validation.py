"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

import duckdb

from data.connections.validation import validate_local_database


def make_sqlite(path: Path) -> Path:
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    return path


def make_duckdb(path: Path) -> Path:
    with duckdb.connect(str(path)) as conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    return path


class LocalFileEngineMismatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_duckdb_engine_rejects_sqlite_file_and_names_the_right_engine(self):
        # DuckDB can read SQLite files only by downloading its sqlite extension at
        # runtime, which fails offline. Point the user at the SQLite engine instead.
        path = make_sqlite(self.tmp / "sales.db")

        ok, message, _ = validate_local_database("duckdb", str(path))

        self.assertFalse(ok)
        self.assertIn("SQLite database", message)
        self.assertIn("Choose SQLite", message)

    def test_sqlite_engine_rejects_duckdb_file_and_names_the_right_engine(self):
        path = make_duckdb(self.tmp / "sales.db")

        ok, message, _ = validate_local_database("sqlite", str(path))

        self.assertFalse(ok)
        self.assertIn("DuckDB database", message)
        self.assertIn("Choose DuckDB", message)

    def test_matching_engines_still_open(self):
        for engine, maker in (("sqlite", make_sqlite), ("duckdb", make_duckdb)):
            with self.subTest(engine=engine):
                ok, message, _ = validate_local_database(engine, str(maker(self.tmp / f"ok-{engine}.db")))
                self.assertTrue(ok, message)


if __name__ == "__main__":
    unittest.main()
