"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import duckdb

from dbagent.agents.dbtools import DBType, build_tool_handler_map, database_connection_scope


class ToolPathBindingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = {}
        for owner in ("alex", "priya"):
            lite, duck = Path(tmp.name) / f"{owner}.sqlite", Path(tmp.name) / f"{owner}.duckdb"
            with closing(sqlite3.connect(lite)) as conn:
                conn.execute(f"CREATE TABLE {owner}_notes (who TEXT)")
                conn.execute(f"INSERT INTO {owner}_notes VALUES ('{owner}')")
                conn.commit()
            with duckdb.connect(str(duck)) as conn:
                conn.execute(f"CREATE TABLE {owner}_notes AS SELECT '{owner}' AS who")
            self.paths[owner] = {"sqlite": str(lite), "duckdb": str(duck)}
        self.tools = build_tool_handler_map()

    def test_tools_read_only_the_session_database(self):
        for engine, db_type in (("sqlite", DBType.SQLITE), ("duckdb", DBType.DUCKDB)):
            other = self.paths["priya"][engine]
            with self.subTest(engine=engine), database_connection_scope(db_type, self.paths["alex"][engine]):
                tables = self.tools[f"list_{engine}_tables"](db_path=other)
                self.assertIn("alex_notes", tables)
                self.assertNotIn("priya_notes", tables)
                sample = self.tools[f"sample_{engine}_rows"](db_path=other, table_name="priya_notes")
                self.assertTrue(sample.startswith("Error"), sample)
                rows = self.tools[f"run_{engine}_readonly"](db_path=other, sql="SELECT who FROM priya_notes")
                self.assertTrue(rows.startswith("Error"), rows)
                self.assertIn("alex", self.tools[f"run_{engine}_readonly"](db_path=other, sql="SELECT who FROM alex_notes"))
        with database_connection_scope(DBType.SQLITE, self.paths["alex"]["sqlite"]):
            plan = self.tools["explain_sqlite_query"](db_path=self.paths["priya"]["sqlite"], sql="SELECT who FROM priya_notes")
            self.assertTrue(plan.startswith("Error"), plan)

    def test_a_server_database_session_has_no_files(self):
        with database_connection_scope(DBType.POSTGRES, "postgresql://db.example/x"):
            for engine in ("sqlite", "duckdb"):
                result = self.tools[f"list_{engine}_tables"](db_path=self.paths["priya"][engine])
                self.assertIn("no database file", result)

    def test_the_given_path_is_used_outside_a_session(self):
        self.assertIn("priya_notes", self.tools["list_sqlite_tables"](db_path=self.paths["priya"]["sqlite"]))


if __name__ == "__main__":
    unittest.main()
