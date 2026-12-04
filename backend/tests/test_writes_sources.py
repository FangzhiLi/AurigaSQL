"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import contextlib
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from data import list_data_sources, resolve_data_source
from data.engines.session import cleanup_data_session, create_data_session
from data.models import DataSource
from data.sources_test_write import is_writable, list_test_write_sources
from data.writes.adapters import SqliteWriteAdapter, PostgresWriteAdapter

PG_ADMIN = os.environ.get("AURIGASQL_TEST_PG_ADMIN_DSN")
BUILDER = Path(__file__).resolve().parents[2] / "tools" / "write_fixtures" / "build_orders.py"


def make_sqlite(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, status TEXT)")
    conn.execute("INSERT INTO orders VALUES (1, 'pending')")
    conn.commit()
    conn.close()


class SourceCases(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "shop.db")
        make_sqlite(self.db)

    def env(self, **extra):
        env = {"AURIGASQL_ENABLE_TEST_WRITES": "true", "AURIGASQL_TEST_WRITE_SQLITE": self.db,
               "AURIGASQL_TEST_WRITE_PG_DSN": "postgresql://writer:secret@127.0.0.1:5/ordersdb"}
        env.update(extra)
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def clear_env(self):
        patcher = patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in ("AURIGASQL_ENABLE_TEST_WRITES", "AURIGASQL_TEST_WRITE_SQLITE",
                    "AURIGASQL_TEST_WRITE_PG_DSN", "AURIGASQL_TEST_WRITE_LABEL"):
            os.environ.pop(key, None)

    def test_switch_off_lists_nothing(self):
        self.clear_env()
        os.environ["AURIGASQL_TEST_WRITE_SQLITE"] = self.db
        self.assertEqual([s.id for s in list_data_sources() if s.id.startswith("test-write:")], [])
        with self.assertRaises(KeyError):
            resolve_data_source("test-write:sqlite")

    def test_switch_on_lists_and_resolves_both(self):
        self.env()
        ids = [s.id for s in list_data_sources() if s.id.startswith("test-write:")]
        self.assertEqual(ids, ["test-write:sqlite", "test-write:postgres"])
        sqlite_src = resolve_data_source("test-write:sqlite")
        pg_src = resolve_data_source("test-write:postgres")
        self.assertEqual(sqlite_src.display_name, "shop · test, writable")
        self.assertEqual(pg_src.display_name, "ordersdb · test, writable")
        self.assertEqual((sqlite_src.source_type, sqlite_src.source_group), ("test_write", "test_write"))
        self.assertTrue(is_writable(sqlite_src) and is_writable(pg_src))

    def test_missing_sqlite_file_is_not_listed(self):
        self.env(AURIGASQL_TEST_WRITE_SQLITE=str(Path(self.tmp.name) / "nope.db"))
        self.assertEqual([s.id for s in list_test_write_sources()], ["test-write:postgres"])

    def test_label_env_replaces_sqlite_display_name_only(self):
        self.env(AURIGASQL_TEST_WRITE_LABEL="Custom label")
        sources = {s.id: s for s in list_test_write_sources()}
        self.assertEqual(sources["test-write:sqlite"].display_name, "Custom label")
        self.assertTrue(sources["test-write:postgres"].display_name.endswith(" · test, writable"))

    def test_public_dict_has_no_dsn(self):
        self.env()
        payload = resolve_data_source("test-write:postgres").to_public_dict()
        self.assertNotIn("dsn", payload)
        self.assertNotIn("secret", str(payload))

    def test_sqlite_session_uses_source_file_directly_and_is_writable(self):
        self.env()
        src = resolve_data_source("test-write:sqlite")
        session = create_data_session(src, "t6-direct")
        self.addCleanup(lambda: __import__("shutil").rmtree(session.workspace_dir, ignore_errors=True))
        self.assertTrue(session.writable)
        self.assertEqual(session.run_config.db_path, self.db)
        self.assertFalse(any(p.suffix == ".db" for p in session.workspace_dir.iterdir()))
        self.assertIn("write_data", session.run_config.prompt_prefix)
        self.assertIn("row limit", session.run_config.prompt_prefix)
        cleanup_data_session(session)
        self.assertTrue(Path(self.db).exists())

    def test_postgres_session_is_writable_but_agent_dsn_is_read_only(self):
        self.env()
        src = resolve_data_source("test-write:postgres")
        session = create_data_session(src, "t6-pg")
        self.addCleanup(lambda: __import__("shutil").rmtree(session.workspace_dir, ignore_errors=True))
        self.assertTrue(session.writable)
        self.assertEqual(src.dsn, "postgresql://writer:secret@127.0.0.1:5/ordersdb")
        self.assertIn("user=writer", session.run_config.db_path)
        self.assertIn("default_transaction_read_only=on", session.run_config.db_path)
        self.assertIn("statement_timeout=60000", session.run_config.db_path)
        self.assertNotIn("read-only", session.run_config.prompt_prefix)
        self.assertIn("write_data", session.run_config.prompt_prefix)

    def test_temporary_session_is_never_writable_and_copies(self):
        self.env()
        for sid in ("test-write:sqlite", "test-write:postgres"):
            session = create_data_session(resolve_data_source(sid), "t6-tmp", temporary=True)
            self.assertFalse(session.writable, sid)
            self.assertNotIn("Data changes are allowed", session.run_config.prompt_prefix)
            if sid.endswith("sqlite"):
                self.assertNotEqual(session.run_config.db_path, self.db)
            cleanup_data_session(session)
        self.assertTrue(Path(self.db).exists())

    def test_user_connection_sqlite_stays_copied_and_read_only(self):
        self.env()
        src = DataSource(id="connection:x", source_group="user_connection", engine="sqlite",
                         display_name="x", ready=True, source_type="user_connection", db_path=Path(self.db))
        self.assertFalse(is_writable(src))
        session = create_data_session(src, "t6-user")
        self.addCleanup(lambda: __import__("shutil").rmtree(session.workspace_dir, ignore_errors=True))
        self.assertFalse(session.writable)
        self.assertNotEqual(session.run_config.db_path, self.db)
        self.assertTrue(Path(session.run_config.db_path).exists())
        cleanup_data_session(session)
        self.assertTrue(Path(self.db).exists())

    def test_switch_off_makes_test_write_source_read_only(self):
        self.env()
        src = resolve_data_source("test-write:sqlite")
        self.clear_env()
        self.assertFalse(is_writable(src))

    def test_sqlite_fixture_builder_is_idempotent_and_adapter_accepts_it(self):
        path = str(Path(self.tmp.name) / "fx.db")
        for _ in range(2):
            subprocess.run([sys.executable, str(BUILDER), "--sqlite", path], check=True, capture_output=True)
        count = sqlite3.connect(path).execute("SELECT count(*) FROM orders").fetchone()[0]
        self.assertEqual(count, 30)
        SqliteWriteAdapter(path).check_table("orders")


@unittest.skipUnless(PG_ADMIN, "AURIGASQL_TEST_PG_ADMIN_DSN not set")
class PostgresFixtureTests(unittest.TestCase):
    def test_builder_creates_owned_table_idempotently(self):
        import psycopg
        with tempfile.TemporaryDirectory() as tmp:
            args = [sys.executable, str(BUILDER), "--sqlite", str(Path(tmp) / "a.db"), "--pg-admin-dsn", PG_ADMIN]
            for _ in range(2):
                out = subprocess.run(args, check=True, capture_output=True, text=True).stdout
        dsn = [l.split("=", 1)[1] for l in out.splitlines() if "TEST_WRITE_PG_DSN=" in l][0]
        with psycopg.connect(dsn) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM orders").fetchone()[0], 30)
            owner = conn.execute("SELECT tableowner FROM pg_tables WHERE tablename='orders'").fetchone()[0]
            self.assertEqual(owner, "writer")
        PostgresWriteAdapter(dsn).check_table("orders")


@unittest.skipUnless(PG_ADMIN, "AURIGASQL_TEST_PG_ADMIN_DSN not set")
class PostgresAgentToolsAreReadOnlyTests(unittest.TestCase):
    """The agent's read tools on the writable Postgres source must never write (only write_data may)."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run(
                [sys.executable, str(BUILDER), "--sqlite", str(Path(tmp) / "a.db"), "--pg-admin-dsn", PG_ADMIN],
                check=True, capture_output=True, text=True,
            ).stdout
        values = dict(l.strip().split("=", 1) for l in out.splitlines() if l.strip().startswith("AURIGASQL_"))
        cls.writer_dsn = values["AURIGASQL_TEST_WRITE_PG_DSN"]
        cls.reader_dsn = values.get("AURIGASQL_TEST_WRITE_PG_RO_DSN")

    def note_of_1(self):
        import psycopg
        with psycopg.connect(self.writer_dsn) as conn:
            return conn.execute("SELECT note FROM orders WHERE id = 1").fetchone()[0]

    def session(self, **extra):
        env = {"AURIGASQL_ENABLE_TEST_WRITES": "true", "AURIGASQL_TEST_WRITE_PG_DSN": self.writer_dsn}
        env.update(extra)
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        if "AURIGASQL_TEST_WRITE_PG_RO_DSN" not in extra:
            os.environ.pop("AURIGASQL_TEST_WRITE_PG_RO_DSN", None)
        session = create_data_session(resolve_data_source("test-write:postgres"), "c1-pg")
        self.addCleanup(lambda: __import__("shutil").rmtree(session.workspace_dir, ignore_errors=True))
        return session

    def attempt_writes(self, session):
        from dbagent.agents import dbtools
        from data.engines.session import execute_final_sql
        attempts = [
            "UPDATE orders SET note = 'hacked' WHERE id = 1",
            "SELECT 1; UPDATE orders SET note = 'hacked' WHERE id = 1",
            "SET SESSION CHARACTERISTICS AS TRANSACTION READ WRITE; COMMIT; "
            "UPDATE orders SET note = 'hacked' WHERE id = 1",
        ]
        outputs = []
        with dbtools.database_connection_scope(session.run_config.db_type, session.run_config.db_path):
            for sql in attempts:
                outputs.append(dbtools.run_postgres_readonly(sql))
                outputs.append(dbtools.validate_postgres_query(sql))
                self.assertIsNone(self.note_of_1(), sql)
        for sql in attempts:
            outputs.append(execute_final_sql(session, sql))
            self.assertIsNone(self.note_of_1(), sql)
        return outputs

    def test_agent_tools_on_writer_dsn_refuse_writes(self):
        session = self.session()
        self.assertTrue(session.writable)
        self.assertIn("default_transaction_read_only=on", session.run_config.db_path)
        outputs = self.attempt_writes(session)
        self.assertTrue(any("read-only" in o for o in outputs), outputs)
        self.assertTrue(any("one SQL statement" in o for o in outputs), outputs)

    def test_reader_role_dsn_is_used_for_agent_tools_when_set(self):
        self.assertTrue(self.reader_dsn, "builder should print AURIGASQL_TEST_WRITE_PG_RO_DSN")
        session = self.session(AURIGASQL_TEST_WRITE_PG_RO_DSN=self.reader_dsn)
        self.assertIn("reader", session.run_config.db_path)
        self.assertIn("default_transaction_read_only=on", session.run_config.db_path)
        self.attempt_writes(session)
        # The write path keeps the writer DSN.
        self.assertEqual(resolve_data_source("test-write:postgres").dsn, self.writer_dsn)
        self.assertNotIn("reader", str(resolve_data_source("test-write:postgres").to_public_dict()))
        from dbagent.agents import dbtools
        with dbtools.database_connection_scope(session.run_config.db_type, session.run_config.db_path):
            self.assertIn('"row_count": 1', dbtools.run_postgres_readonly("SELECT id FROM orders WHERE id = 1"))


class DuckDbSourceTests(unittest.TestCase):
    def setUp(self):
        import duckdb

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = str(Path(self.tmp.name) / "shop.duckdb")
        with duckdb.connect(self.db) as conn:
            conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, status VARCHAR)")
            conn.execute("INSERT INTO orders VALUES (1, 'pending')")
        patcher = patch.dict(os.environ, {"AURIGASQL_ENABLE_TEST_WRITES": "true", "AURIGASQL_TEST_WRITE_DUCKDB": self.db})
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in ("AURIGASQL_TEST_WRITE_SQLITE", "AURIGASQL_TEST_WRITE_PG_DSN"):
            os.environ.pop(key, None)

    def test_listed_resolved_and_writable(self):
        self.assertEqual([s.id for s in list_test_write_sources()], ["test-write:duckdb"])
        src = resolve_data_source("test-write:duckdb")
        self.assertEqual((src.engine, src.display_name), ("duckdb", "shop · test, writable"))
        self.assertTrue(is_writable(src))
        from data.writes.adapters import DuckDbWriteAdapter, adapter_for

        self.assertIsInstance(adapter_for(src), DuckDbWriteAdapter)

    def test_missing_file_is_not_listed(self):
        os.environ["AURIGASQL_TEST_WRITE_DUCKDB"] = str(Path(self.tmp.name) / "nope.duckdb")
        self.assertEqual(list_test_write_sources(), [])

    def test_session_uses_the_file_in_place(self):
        session = create_data_session(resolve_data_source("test-write:duckdb"), "t-duck")
        self.addCleanup(lambda: __import__("shutil").rmtree(session.workspace_dir, ignore_errors=True))
        self.assertTrue(session.writable)
        self.assertEqual(session.run_config.db_path, self.db)
        self.assertIn("write_data", session.run_config.prompt_prefix)
        cleanup_data_session(session)
        self.assertTrue(Path(self.db).exists())

    def test_temporary_session_copies_and_is_read_only(self):
        session = create_data_session(resolve_data_source("test-write:duckdb"), "t-duck-tmp", temporary=True)
        self.assertFalse(session.writable)
        self.assertNotEqual(session.run_config.db_path, self.db)
        self.assertNotIn("Data changes are allowed", session.run_config.prompt_prefix)
        cleanup_data_session(session)
