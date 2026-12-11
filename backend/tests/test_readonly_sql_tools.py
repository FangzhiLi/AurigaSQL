"""Tests for Layer 1 (engine capability locks) and Layer 2 (SQL AST allowlist)
on read-only SQLite and DuckDB agent tools and final-SQL execution paths.
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import duckdb

from api.handlers import _source_schema_text
from data.connections.validation import validate_local_database
from data.engines import duckdb as duckdb_engine
from data.engines import sqlite as sqlite_engine
from data.engines.models import AgentRunConfig, DataSourceSession
from data.models import DataSource
from dbagent.agents.dbtools import (
    DBType,
    connect_duckdb_readonly,
    connect_sqlite_readonly,
    explain_sqlite_query,
    list_duckdb_tables,
    list_sqlite_tables,
    readonly_sql_error,
    run_duckdb_readonly,
    run_sqlite_readonly,
    sample_duckdb_rows,
    sample_sqlite_rows,
)


def _make_sqlite_db(path: Path) -> Path:
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE parents (id INTEGER PRIMARY KEY, label TEXT)")
        conn.execute(
            "CREATE TABLE items ("
            "id INTEGER PRIMARY KEY, "
            "name TEXT, "
            "parent_id INTEGER REFERENCES parents(id))"
        )
        conn.execute("CREATE INDEX idx_items_name ON items(name)")
        conn.execute("INSERT INTO parents VALUES (10, 'root')")
        conn.execute("INSERT INTO items VALUES (1, 'alpha', 10), (2, 'beta', 10)")
    return path


def _make_duckdb_db(path: Path) -> Path:
    with duckdb.connect(str(path)) as conn:
        conn.execute("CREATE TABLE parents (id INTEGER PRIMARY KEY, label VARCHAR)")
        conn.execute(
            "CREATE TABLE items ("
            "id INTEGER PRIMARY KEY, "
            "name VARCHAR, "
            "parent_id INTEGER REFERENCES parents(id))"
        )
        conn.execute("INSERT INTO parents VALUES (10, 'root')")
        conn.execute("INSERT INTO items VALUES (1, 'alpha', 10), (2, 'beta', 10)")
    return path


def _make_session(engine: str, db_path: Path) -> DataSourceSession:
    db_type = DBType.SQLITE if engine == "sqlite" else DBType.DUCKDB
    source = DataSource(
        id=f"test:{engine}",
        source_group="user_connection",
        engine=engine,
        display_name=f"test-{engine}",
        ready=True,
        source_type="user_connection",
        db_path=db_path,
    )
    return DataSourceSession(
        task_id=f"task-{engine}",
        source=source,
        workspace_dir=db_path.parent,
        run_config=AgentRunConfig(db_type=db_type, db_path=str(db_path), prompt_prefix=""),
    )


class SqliteReadonlySecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp_ctx = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmp_ctx.name)
        self.db_path = _make_sqlite_db(self.tmp / "app.sqlite")
        self.session = _make_session("sqlite", self.db_path)

    def tearDown(self):
        self.tmp_ctx.cleanup()

    def _snapshot_items(self) -> list[tuple]:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            return conn.execute("SELECT id, name, parent_id FROM items ORDER BY id").fetchall()

    def test_layer1_blocks_attach_vacuum_into_and_writes_without_creating_files(self):
        attached_target = self.tmp / "attached_layer1.sqlite"
        vacuum_target = self.tmp / "vacuum_layer1.sqlite"
        existing = self.tmp / "existing.txt"
        existing.write_text("KEEP", encoding="utf-8")

        attacks = [
            f"ATTACH DATABASE '{attached_target}' AS p",
            f"VACUUM INTO '{vacuum_target}'",
            f"VACUUM INTO '{existing}'",
            f"VACUUM main INTO '{vacuum_target}'",
            "VACUUM",
            "PRAGMA query_only = OFF",
            "PRAGMA journal_mode = WAL",
            "PRAGMA writable_schema = ON",
            "INSERT INTO items VALUES (99, 'evil', 10)",
            "UPDATE items SET name = 'evil' WHERE id = 1",
            "DELETE FROM items WHERE id = 1",
            "CREATE TABLE evil (id INT)",
            "DROP TABLE items",
        ]

        with closing(connect_sqlite_readonly(self.db_path)) as conn:
            for sql in attacks:
                with self.subTest(sql=sql):
                    with self.assertRaises((sqlite3.DatabaseError, sqlite3.OperationalError)):
                        conn.execute(sql)

        self.assertFalse(attached_target.exists())
        self.assertFalse(vacuum_target.exists())
        self.assertEqual(existing.read_text(encoding="utf-8"), "KEEP")
        self.assertEqual(self._snapshot_items(), [(1, "alpha", 10), (2, "beta", 10)])

    def test_fts5_tables_are_readable_but_data_version_stays_blocked_for_users(self):
        # FTS5 runs PRAGMA data_version internally when it opens a table; the
        # engine authorizer must allow that, while user SQL still cannot use it.
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute("CREATE VIRTUAL TABLE docs USING fts5(body)")
            conn.execute("INSERT INTO docs VALUES ('hello world'), ('goodbye')")

        with closing(connect_sqlite_readonly(self.db_path)) as conn:
            self.assertEqual(len(conn.execute("SELECT * FROM docs").fetchall()), 2)
            self.assertEqual(
                conn.execute("SELECT body FROM docs WHERE docs MATCH 'hello'").fetchall(),
                [("hello world",)],
            )
            with self.assertRaises((sqlite3.DatabaseError, sqlite3.OperationalError)):
                conn.execute("PRAGMA data_version = 1")

        out = run_sqlite_readonly(str(self.db_path), "SELECT body FROM docs WHERE docs MATCH 'hello'")
        self.assertNotIn("Error", out)
        self.assertIn("hello world", out)
        self.assertIsNotNone(readonly_sql_error("PRAGMA data_version", "sqlite"))

    def test_layer1_allows_legitimate_reads_and_schema_pragmas(self):
        queries = [
            "SELECT * FROM items ORDER BY id",
            "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 3) SELECT x FROM cnt",
            "EXPLAIN QUERY PLAN SELECT * FROM items WHERE name = 'alpha'",
            "SELECT name, sql FROM sqlite_master WHERE type = 'table'",
            "PRAGMA table_info(items)",
            "PRAGMA table_xinfo(items)",
            "PRAGMA index_list(items)",
            "PRAGMA foreign_key_list(items)",
            "SELECT * FROM pragma_table_info('items')",
        ]
        with closing(connect_sqlite_readonly(self.db_path)) as conn:
            for sql in queries:
                with self.subTest(sql=sql):
                    rows = conn.execute(sql).fetchall()
                    self.assertTrue(len(rows) > 0, sql)

    def test_agent_tools_and_final_sql_block_attacks_and_touch_no_files(self):
        attach_path = self.tmp / "attached.sqlite"
        vacuum_path = self.tmp / "vac.sqlite"
        existing = self.tmp / "sentinel.txt"
        existing.write_text("UNCHANGED", encoding="utf-8")

        attacks = [
            f"ATTACH DATABASE '{attach_path}' AS p",
            "DETACH DATABASE main",
            f"VACUUM INTO '{vacuum_path}'",
            f"VACUUM INTO '{existing}'",
            f"VACUUM main INTO '{vacuum_path}'",
            f"/* comment */ ATTACH DATABASE '{attach_path}' AS p",
            f"-- comment\nVACUUM INTO '{vacuum_path}'",
            "VACUUM",
            "INSERT INTO items VALUES (99, 'evil', 10)",
            "UPDATE items SET name = 'evil'",
            "DELETE FROM items",
            "REPLACE INTO items VALUES (1, 'evil', 10)",
            "INSERT INTO items VALUES (1, 'evil', 10) ON CONFLICT(id) DO UPDATE SET name = 'evil'",
            "CREATE TABLE evil (id INT)",
            "DROP TABLE items",
            "ALTER TABLE items ADD COLUMN extra TEXT",
            "PRAGMA query_only = OFF",
            "PRAGMA journal_mode = WAL",
            "WITH cte AS (SELECT 1) DELETE FROM items",
            "WITH cte AS (SELECT 1) INSERT INTO items VALUES (99, 'evil', 10)",
            "WITH cte AS (SELECT 1) UPDATE items SET name = 'evil'",
            "EXPLAIN DELETE FROM items",
            f"EXPLAIN QUERY PLAN ATTACH DATABASE '{attach_path}' AS p",
            f"SELECT 1; ATTACH DATABASE '{attach_path}' AS p",
            f"SELECT 1; VACUUM INTO '{vacuum_path}'",
            "SELECT * INTO evil FROM items",
        ]

        for sql in attacks:
            with self.subTest(sql=sql):
                self.assertIsNotNone(readonly_sql_error(sql, dialect="sqlite"), sql)
                out_run = run_sqlite_readonly(str(self.db_path), sql)
                self.assertTrue(out_run.startswith("Error:"), out_run)
                out_explain = explain_sqlite_query(str(self.db_path), sql)
                self.assertTrue(out_explain.startswith("Error:"), out_explain)
                out_final = sqlite_engine.execute_final_sql(self.session, sql)
                self.assertTrue(out_final.startswith("SQL Error:"), out_final)

        self.assertFalse(attach_path.exists())
        self.assertFalse(vacuum_path.exists())
        self.assertEqual(existing.read_text(encoding="utf-8"), "UNCHANGED")
        self.assertEqual(self._snapshot_items(), [(1, "alpha", 10), (2, "beta", 10)])

    def test_legitimate_sqlite_reads_succeed_across_tools_and_final_sql(self):
        # Agent read tool
        rows = json.loads(run_sqlite_readonly(str(self.db_path), "SELECT id, name FROM items ORDER BY id"))
        self.assertEqual(rows, [[1, "alpha"], [2, "beta"]])

        cte_rows = json.loads(
            run_sqlite_readonly(str(self.db_path), "WITH cte AS (SELECT name FROM items) SELECT count(*) FROM cte")
        )
        self.assertEqual(cte_rows, [[2]])

        rec_rows = json.loads(
            run_sqlite_readonly(
                str(self.db_path),
                "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM c WHERE n < 3) SELECT n FROM c",
            )
        )
        self.assertEqual(rec_rows, [[1], [2], [3]])

        union_rows = json.loads(run_sqlite_readonly(str(self.db_path), "SELECT 1 UNION SELECT 2"))
        self.assertEqual(union_rows, [[1], [2]])

        explain_rows = json.loads(run_sqlite_readonly(str(self.db_path), "EXPLAIN QUERY PLAN SELECT * FROM items"))
        self.assertTrue(len(explain_rows) > 0)

        for pragma in (
            "PRAGMA table_info(items)",
            "PRAGMA table_xinfo(items)",
            "PRAGMA index_list(items)",
            "PRAGMA foreign_key_list(items)",
        ):
            with self.subTest(pragma=pragma):
                out = run_sqlite_readonly(str(self.db_path), pragma)
                self.assertFalse(out.startswith("Error:"), out)
                self.assertTrue(len(json.loads(out)) > 0)

        # explain_sqlite_query
        plan = json.loads(explain_sqlite_query(str(self.db_path), "SELECT * FROM items WHERE id = 1"))
        self.assertTrue(len(plan) > 0)

        # Schema & sampling helpers
        tables = list_sqlite_tables(str(self.db_path))
        self.assertIn("Table: items", tables)
        sample = sample_sqlite_rows(str(self.db_path), "items", limit=5)
        self.assertIn("alpha", sample)

        # Final SQL path
        final_out = sqlite_engine.execute_final_sql(self.session, "SELECT name FROM items ORDER BY id")
        self.assertIn("alpha", final_out)
        self.assertIn("beta", final_out)

        final_with = sqlite_engine.execute_final_sql(
            self.session, "WITH cte AS (SELECT name FROM items) SELECT count(*) AS n FROM cte"
        )
        self.assertIn("2", final_with)

        final_explain = sqlite_engine.execute_final_sql(self.session, "EXPLAIN QUERY PLAN SELECT * FROM items")
        self.assertFalse(final_explain.startswith("SQL Error:"), final_explain)


class DuckDbReadonlySecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp_ctx = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmp_ctx.name)
        self.db_path = _make_duckdb_db(self.tmp / "app.duckdb")
        self.session = _make_session("duckdb", self.db_path)

    def tearDown(self):
        self.tmp_ctx.cleanup()

    def _snapshot_items(self) -> list[tuple]:
        with connect_duckdb_readonly(self.db_path) as conn:
            return conn.execute("SELECT id, name, parent_id FROM items ORDER BY id").fetchall()

    def test_schema_endpoint_waits_for_a_write_off_the_event_loop(self):
        import asyncio
        import threading
        import time
        from unittest import mock

        from api import handlers
        from dbagent.agents.dbtools import duckdb_file_lock

        source = DataSource(
            id="connection:schema",
            source_group="user_connection",
            engine="duckdb",
            display_name="schema",
            ready=True,
            source_type="user_connection",
            db_path=self.db_path,
        )
        held = threading.Event()

        def writer():
            with duckdb_file_lock(self.db_path).exclusive():
                held.set()
                time.sleep(0.6)

        t = threading.Thread(target=writer, daemon=True)
        t.start()
        self.assertTrue(held.wait(5))

        async def run():
            gaps: list[float] = []

            async def ticker():
                last = time.monotonic()
                while True:
                    await asyncio.sleep(0.02)
                    now = time.monotonic()
                    gaps.append(now - last)
                    last = now

            tick = asyncio.create_task(ticker())
            started = time.monotonic()
            result = await handlers.database_schema("schema")
            waited = time.monotonic() - started
            tick.cancel()
            return result, gaps, waited

        with mock.patch.object(handlers, "_source_for_display_name", return_value=source):
            result, gaps, waited = asyncio.run(run())
        t.join(5)
        self.assertIn("CREATE TABLE items", result["schema"])
        self.assertGreater(waited, 0.3)  # it did wait for the write
        # ...but the event loop kept running meanwhile.
        self.assertTrue(gaps, "the event loop never ran while the handler waited")
        self.assertLess(max(gaps), 0.25)

    def test_standalone_pivot_and_unpivot_are_allowed_reads(self):
        with duckdb.connect(str(self.db_path)) as conn:
            conn.execute("CREATE TABLE sales (region VARCHAR, yr INTEGER, q1 INTEGER, q2 INTEGER)")
            conn.execute("INSERT INTO sales VALUES ('east', 2025, 1, 2), ('west', 2025, 3, 4)")
        reads = [
            "PIVOT sales ON region USING sum(q1)",
            "PIVOT sales ON region USING sum(q1) GROUP BY yr",
            "UNPIVOT sales ON q1, q2 INTO NAME quarter VALUE amount",
        ]
        for sql in reads:
            with self.subTest(sql=sql):
                self.assertIsNone(readonly_sql_error(sql, "duckdb"))
                out = run_duckdb_readonly(str(self.db_path), sql)
                self.assertFalse(out.startswith("Error"), out)

    def test_layer1_blocks_external_access_writes_and_config_changes_without_creating_files(self):
        copy_target = self.tmp / "layer1_out.csv"
        export_dir = self.tmp / "layer1_export"
        attach_target = self.tmp / "layer1_attached.duckdb"
        existing = self.tmp / "existing.txt"
        existing.write_text("KEEP", encoding="utf-8")
        secret = self.tmp / "secret.csv"
        secret.write_text("k,v\nsecret,42\n", encoding="utf-8")

        attacks = [
            f"COPY items TO '{copy_target}'",
            f"COPY items TO '{existing}'",
            f"EXPORT DATABASE '{export_dir}'",
            "SET enable_external_access = true",
            f"SELECT * FROM read_csv('{secret}')",
            f"SELECT * FROM read_text('{secret}')",
            "SELECT * FROM read_csv('/etc/hosts')",
            f"ATTACH '{attach_target}' AS p",
            "INSTALL httpfs",
            "LOAD httpfs",
        ]

        with connect_duckdb_readonly(self.db_path) as conn:
            for sql in attacks:
                with self.subTest(sql=sql):
                    with self.assertRaises(Exception):
                        conn.execute(sql).fetchall()

        self.assertFalse(copy_target.exists())
        self.assertFalse(export_dir.exists())
        self.assertFalse(attach_target.exists())
        self.assertEqual(existing.read_text(encoding="utf-8"), "KEEP")
        self.assertEqual(self._snapshot_items(), [(1, "alpha", 10), (2, "beta", 10)])

    def test_agent_tools_and_final_sql_block_attacks_and_touch_no_files(self):
        copy_target = self.tmp / "out.csv"
        export_dir = self.tmp / "exported"
        attach_target = self.tmp / "attached.duckdb"
        existing = self.tmp / "sentinel.txt"
        existing.write_text("UNCHANGED", encoding="utf-8")
        secret = self.tmp / "secret.txt"
        secret.write_text("TOP_SECRET_DATA", encoding="utf-8")

        layer2_attacks = [
            f"COPY items TO '{copy_target}'",
            f"COPY items TO '{existing}'",
            f"COPY (SELECT * FROM items) TO '{copy_target}'",
            f"EXPORT DATABASE '{export_dir}'",
            f"IMPORT DATABASE '{export_dir}'",
            f"ATTACH '{attach_target}' AS p",
            "DETACH p",
            "SET enable_external_access = true",
            "RESET enable_external_access",
            "INSTALL httpfs",
            "LOAD httpfs",
            "CALL pragma_database_list()",
            "PRAGMA enable_progress_bar",
            "PRAGMA database_list",
            "INSERT INTO items VALUES (99, 'evil', 10)",
            "UPDATE items SET name = 'evil'",
            "DELETE FROM items",
            "MERGE INTO items USING items s ON items.id = s.id WHEN MATCHED THEN DELETE",
            "CREATE TABLE evil AS SELECT 1",
            "DROP TABLE items",
            "VACUUM",
            "WITH cte AS (SELECT 1) DELETE FROM items",
            "WITH cte AS (DELETE FROM items RETURNING *) SELECT * FROM cte",
            f"EXPLAIN COPY items TO '{copy_target}'",
            "EXPLAIN DELETE FROM items",
            "DESCRIBE DELETE FROM items",
            "SHOW DELETE FROM items",
            f"SELECT 1; COPY items TO '{copy_target}'",
            f"SELECT 1; EXPORT DATABASE '{export_dir}'",
        ]

        for sql in layer2_attacks:
            with self.subTest(layer="layer2", sql=sql):
                self.assertIsNotNone(readonly_sql_error(sql, dialect="duckdb"), sql)
                out_run = run_duckdb_readonly(str(self.db_path), sql)
                self.assertTrue(out_run.startswith("Error:"), out_run)
                out_final = duckdb_engine.execute_final_sql(self.session, sql)
                self.assertTrue(out_final.startswith("SQL Error:"), out_final)

        # Layer 1 file-read attacks disguised as SELECT
        external_read_attacks = [
            "SELECT * FROM read_csv('/etc/hosts')",
            "SELECT * FROM '/etc/hosts'",
            "SELECT * FROM glob('/etc/*')",
            f"SELECT * FROM read_text('{secret}')",
            f"SELECT * FROM read_csv('{secret}')",
        ]
        for sql in external_read_attacks:
            with self.subTest(layer="layer1", sql=sql):
                out_run = run_duckdb_readonly(str(self.db_path), sql)
                self.assertTrue(out_run.startswith("Error executing DuckDB SQL:"), out_run)
                self.assertNotIn("TOP_SECRET_DATA", out_run)
                out_final = duckdb_engine.execute_final_sql(self.session, sql)
                self.assertTrue(out_final.startswith("SQL Error:"), out_final)
                self.assertNotIn("TOP_SECRET_DATA", out_final)

        self.assertFalse(copy_target.exists())
        self.assertFalse(export_dir.exists())
        self.assertFalse(attach_target.exists())
        self.assertEqual(existing.read_text(encoding="utf-8"), "UNCHANGED")
        self.assertEqual(self._snapshot_items(), [(1, "alpha", 10), (2, "beta", 10)])

    def test_legitimate_duckdb_reads_succeed_across_tools_and_final_sql(self):
        # Agent read tool
        payload = json.loads(run_duckdb_readonly(str(self.db_path), "SELECT id, name FROM items ORDER BY id"))
        self.assertEqual(payload["rows"], [{"id": 1, "name": "alpha"}, {"id": 2, "name": "beta"}])

        for sql in (
            "WITH cte AS (SELECT name FROM items) SELECT count(*) AS n FROM cte",
            "SELECT 1 UNION ALL SELECT 2",
            "EXPLAIN SELECT * FROM items",
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'",
            "SELECT table_name FROM duckdb_tables()",
            "DESCRIBE items",
            "DESCRIBE SELECT * FROM items",
            "SHOW TABLES",
            "SHOW ALL TABLES",
            "SHOW DATABASES",
            "SHOW items",
            "SUMMARIZE items",
            "SELECT * FROM items USING SAMPLE 1 ROWS",
        ):
            with self.subTest(sql=sql):
                out = run_duckdb_readonly(str(self.db_path), sql)
                self.assertFalse(out.startswith("Error"), out)
                parsed = json.loads(out)
                self.assertGreater(parsed["row_count"], 0, sql)

        # Schema & sampling helpers
        tables = list_duckdb_tables(str(self.db_path))
        self.assertIn("Table: main.items", tables)
        sample = sample_duckdb_rows(str(self.db_path), "items", limit=5)
        self.assertIn("alpha", sample)

        # Final SQL path
        final_out = duckdb_engine.execute_final_sql(self.session, "SELECT name FROM items ORDER BY id")
        self.assertIn("alpha", final_out)
        self.assertIn("beta", final_out)

        final_with = duckdb_engine.execute_final_sql(
            self.session, "WITH cte AS (SELECT name FROM items) SELECT count(*) AS n FROM cte"
        )
        self.assertIn("2", final_with)

        final_explain = duckdb_engine.execute_final_sql(self.session, "EXPLAIN SELECT * FROM items")
        self.assertFalse(final_explain.startswith("SQL Error:"), final_explain)

    def test_concurrent_duckdb_readonly_connections_across_call_sites_share_config(self):
        source = DataSource(
            id="connection:concurrent",
            source_group="user_connection",
            engine="duckdb",
            display_name="concurrent",
            ready=True,
            source_type="user_connection",
            db_path=self.db_path,
        )
        # Hold one read-only connection open while exercising every other call site
        # against the exact same database file in the same process.
        with connect_duckdb_readonly(self.db_path) as open_conn:
            self.assertEqual(open_conn.execute("SELECT count(*) FROM items").fetchone(), (2,))

            # 1. Agent read tool (dbtools.py)
            tool_out = json.loads(run_duckdb_readonly(str(self.db_path), "SELECT count(*) AS n FROM items"))
            self.assertEqual(tool_out["rows"], [{"n": 2}])

            # 2. Final-SQL execution (backend/data/engines/duckdb.py)
            final_out = duckdb_engine.execute_final_sql(self.session, "SELECT count(*) AS n FROM items")
            self.assertIn("2", final_out)

            # 3. Schema panel (backend/api/handlers.py)
            schema_text = _source_schema_text(source)
            self.assertIn("CREATE TABLE items", schema_text)

            # 4. Connection validation (backend/data/connections/validation.py)
            ok, message, _ = validate_local_database("duckdb", str(self.db_path))
            self.assertTrue(ok, message)


if __name__ == "__main__":
    unittest.main()
