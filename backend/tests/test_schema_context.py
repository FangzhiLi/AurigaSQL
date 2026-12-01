"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests.

Ported from FangzhiLi/dbAgent@e9e18f8 and @0b9fc04 (tests/test_schema_context.py),
adapted to AurigaSQL's SQLAgent signature and its stop-on-unreadable-schema rule.
"""
from __future__ import annotations

import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dbagent.agents.dbtools import DBType, list_sqlite_tables
from dbagent.agents.schema_context import build_schema_context, build_sqlite_mschema
from dbagent.agents.sql_agent import SQLAgent
from dbagent.config import AgentConfig


class SchemaContextTests(unittest.TestCase):
    def test_mschema_failure_falls_back_to_ddl_with_warning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "demo.sqlite"
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY)")
            agent = SQLAgent(None, AgentConfig(schema_format="xiyan"))
            with patch("dbagent.agents.schema_context._description_rows", side_effect=PermissionError("CSV unreadable")):
                with self.assertLogs("dbagent.agents.sql_agent", level="WARNING") as logs:
                    prompt = agent._build_system_prompt(db_type=DBType.SQLITE, db_path=str(db))
            self.assertEqual(prompt.rsplit("Database schema:\n", 1)[1], list_sqlite_tables(str(db)))
            self.assertIn("mschema_failed_fallback_to_ddl", logs.output[0])
            self.assertIn("CSV unreadable", logs.output[0])
            self.assertIn(str(db), logs.output[0])

    def test_missing_database_fails_like_ddl(self) -> None:
        # AurigaSQL stops before the model call when the schema cannot be read
        # (see test_runtime_progress); xiyan falls back to DDL and fails the same way.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "missing.sqlite"
            agent = SQLAgent(None, AgentConfig(schema_format="xiyan"))
            with self.assertLogs("dbagent.agents.sql_agent", level="WARNING"):
                with self.assertRaisesRegex(RuntimeError, "Error fetching tables: database file not found:"):
                    agent._build_system_prompt(db_type=DBType.SQLITE, db_path=str(db))
            self.assertFalse(db.exists())

    def test_case_insensitive_foreign_key_tables_explicit_and_implicit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "demo.sqlite"
            with sqlite3.connect(db) as conn:
                conn.executescript('''
                    PRAGMA foreign_keys=ON;
                    CREATE TABLE Parent(a INTEGER, b INTEGER, PRIMARY KEY(a,b));
                    CREATE TABLE implicit_child(x INTEGER, y INTEGER, FOREIGN KEY(x,y) REFERENCES parent);
                    CREATE TABLE explicit_child(x INTEGER, y INTEGER, FOREIGN KEY(x,y) REFERENCES PARENT(a,b));
                    INSERT INTO Parent VALUES(1,2);
                    INSERT INTO implicit_child VALUES(1,2);
                    INSERT INTO explicit_child VALUES(1,2);
                ''')
            rendered = build_schema_context(str(db))
            self.assertIn("# Table: Parent", rendered)
            for child in ("implicit_child", "explicit_child"):
                self.assertIn(f"{child}.x=Parent.a", rendered)
                self.assertIn(f"{child}.y=Parent.b", rendered)

    def test_sample_display_preserves_date_url_and_length_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "demo.sqlite"
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE samples(day DATE, label VARCHAR(20), long TEXT, huge TEXT, url TEXT, binary BLOB, blank TEXT)")
                conn.executemany("INSERT INTO samples VALUES (?,?,?,?,?,?,?)", [
                    ("2026-01-01", "first", "x" * 60, "x" * 110, "plain", b"data", ""),
                    ("2026-01-02", "second", "short", "short", "https://example.org", b"data", ""),
                ])
            rendered = build_schema_context(str(db))
            self.assertIs(build_sqlite_mschema, build_schema_context)
            self.assertIn("(day:DATE, Examples: [2026-01-01])", rendered)
            self.assertIn("(label:VARCHAR, Examples: [first, second])", rendered)
            self.assertIn(f"(long:TEXT, Examples: [{'x' * 60}])", rendered)
            for field, kind in [("huge", "TEXT"), ("url", "TEXT"), ("binary", "BLOB"), ("blank", "TEXT")]:
                self.assertIn(f"({field}:{kind})", rendered)

    def test_descriptions_samples_and_implicit_composite_foreign_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db = root / "demo.sqlite"
            with sqlite3.connect(db) as conn:
                conn.executescript('''
                    CREATE TABLE parent (a INTEGER, b INTEGER, PRIMARY KEY (a,b));
                    CREATE TABLE child (
                        x INTEGER, y INTEGER, "odd""name" TEXT,
                        FOREIGN KEY(x,y) REFERENCES parent
                    );
                    INSERT INTO parent VALUES (1,2);
                    INSERT INTO child VALUES (1,2,'example');
                ''')
            descriptions = root / "database_description"
            descriptions.mkdir()
            with (descriptions / "child.csv").open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["original_column_name", "column_name", "column_description", "value_description"])
                writer.writeheader()
                writer.writerow(dict(original_column_name='odd"name', column_name="Readable name", column_description="A public description", value_description="A documented value"))
            # The extractor must never read benchmark labels alongside the DB.
            (root / "dev.json").write_text('{"SQL":"SECRET_REFERENCE_SQL"}')
            before = db.read_bytes()
            rendered = build_sqlite_mschema(str(db))
            self.assertIn("A public description", rendered)
            self.assertIn("Readable name", rendered)
            self.assertIn("A documented value", rendered)
            self.assertIn('odd"name:TEXT', rendered)
            self.assertIn("Examples: [example]", rendered)
            self.assertIn("child.x=parent.a", rendered)
            self.assertIn("child.y=parent.b", rendered)
            self.assertNotIn("SECRET_REFERENCE_SQL", rendered)
            self.assertEqual(db.read_bytes(), before)

    def test_missing_descriptions_empty_table_view_and_generated_column(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "demo.sqlite"
            with sqlite3.connect(db) as conn:
                conn.executescript('''
                    CREATE TABLE empty (id INTEGER PRIMARY KEY, payload BLOB);
                    CREATE TABLE numbers (n INTEGER, twice INTEGER GENERATED ALWAYS AS (n*2));
                    INSERT INTO numbers(n) VALUES (4);
                    CREATE VIEW number_view AS SELECT twice FROM numbers;
                ''')
            rendered = build_sqlite_mschema(str(db))
            self.assertIn("# Table: empty", rendered)
            self.assertIn("id:INTEGER, Primary Key", rendered)
            self.assertIn("twice:INTEGER, Examples: [8]", rendered)
            self.assertIn("# Table: number_view", rendered)
            self.assertNotIn("Examples:", build_sqlite_mschema(str(db), sample_rows=0))

    def test_opt_in_prompt_and_config_roundtrip(self) -> None:
        from dataclasses import asdict

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "demo.sqlite"
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE values_table (n INTEGER)")
                conn.execute("INSERT INTO values_table VALUES (7)")
            ddl_agent = SQLAgent(None, AgentConfig())
            xiyan_agent = SQLAgent(None, AgentConfig(schema_format="xiyan"))
            arguments = dict(db_type=DBType.SQLITE, db_path=str(db))
            baseline = ddl_agent._build_system_prompt(**arguments)
            variant = xiyan_agent._build_system_prompt(**arguments)
            self.assertEqual(baseline.rsplit("Database schema:\n", 1)[1], list_sqlite_tables(str(db)))
            self.assertIn("【DB_ID】 demo", variant)
            self.assertIn("Examples: [7]", variant)
            self.assertEqual(AgentConfig(**asdict(xiyan_agent.config)).schema_format, "xiyan")
            with self.assertRaises(ValueError):
                AgentConfig(schema_format="unsupported")


if __name__ == "__main__":
    unittest.main()
