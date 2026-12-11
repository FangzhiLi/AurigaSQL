"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import duckdb

from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from data.connections import validation
from data.connections.validation import build_postgres_dsn, validate_local_database


def make_sqlite(path: Path) -> Path:
    with closing(sqlite3.connect(path)) as conn, conn:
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


def dsn_params(sslmode: str) -> dict:
    dsn = build_postgres_dsn(host="db.example.com", port=5432, database="sales",
                             username="reader", password="pw", sslmode=sslmode)
    return {k: v[0] for k, v in parse_qs(urlparse(dsn).query).items()}


class PostgresCertificateVerificationTests(unittest.TestCase):
    def test_verify_full_uses_the_system_trust_store(self):
        # Without sslrootcert, libpq looks for ~/.postgresql/root.crt on the backend
        # host, which normally does not exist, so verify-full always failed.
        with patch.object(validation, "_libpq_version", return_value=160000):
            self.assertEqual(dsn_params("verify-full").get("sslrootcert"), "system")

    def test_other_modes_do_not_set_a_root_certificate(self):
        # libpq rejects verify-ca together with sslrootcert=system.
        for mode in ("disable", "allow", "prefer", "require", "verify-ca"):
            with self.subTest(mode=mode), patch.object(validation, "_libpq_version", return_value=160000):
                self.assertNotIn("sslrootcert", dsn_params(mode))

    def test_old_libpq_keeps_previous_behaviour(self):
        # libpq < 16 would read "system" as a file name, so leave the DSN unchanged.
        with patch.object(validation, "_libpq_version", return_value=150004):
            self.assertNotIn("sslrootcert", dsn_params("verify-full"))

    def test_verify_ca_without_a_ca_file_explains_what_to_choose(self):
        with patch.object(validation, "_user_root_certificate_exists", return_value=False):
            ok, message = validation.validate_postgres_connection(
                host="db.example.com", port=5432, database="sales",
                username="reader", password="pw", sslmode="verify-ca")
        self.assertFalse(ok)
        self.assertIn("verify-full", message)
        self.assertIn("require", message)

    def test_read_only_session_options_are_kept(self):
        with patch.object(validation, "_libpq_version", return_value=160000):
            self.assertIn("default_transaction_read_only=on", dsn_params("verify-full")["options"])


if __name__ == "__main__":
    unittest.main()


class PostgresReadOnlyDsnTests(unittest.TestCase):
    def test_adds_read_only_options_to_key_value_and_url_dsns(self):
        from psycopg.conninfo import conninfo_to_dict

        for dsn in ("host=h port=5 dbname=d user=u password=p", "postgresql://u:p@h:5/d"):
            info = conninfo_to_dict(validation.postgres_read_only_dsn(dsn))
            self.assertEqual((info["host"], info["user"], info["dbname"]), ("h", "u", "d"))
            self.assertEqual(info["options"], validation.POSTGRES_READ_ONLY_OPTIONS)

    def test_keeps_existing_options_and_does_not_duplicate(self):
        from psycopg.conninfo import conninfo_to_dict

        info = conninfo_to_dict(validation.postgres_read_only_dsn("host=h dbname=d options='-c search_path=s'"))
        self.assertEqual(info["options"], "-c search_path=s " + validation.POSTGRES_READ_ONLY_OPTIONS)
        built = build_postgres_dsn(host="h", port=5, database="d", username="u", password="p")
        self.assertEqual(validation.postgres_read_only_dsn(built), built)


class SingleStatementTests(unittest.TestCase):
    def test_single_statement_error(self):
        from dbagent.agents.dbtools import single_statement_error

        for ok in ("SELECT 1", "SELECT ';' AS x;", "select $$a;b$$", "select 1 -- ;x"):
            self.assertIsNone(single_statement_error(ok), ok)
        for bad in ("SELECT 1; UPDATE t SET a = 1", "SET x = 1; COMMIT; UPDATE t SET a = 1"):
            self.assertEqual(single_statement_error(bad), "Only one SQL statement is allowed.")
        self.assertIn("Could not check", single_statement_error("select 'unterminated"))
