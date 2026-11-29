"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests.

The Postgres and MySQL cases run only when a live server is given:
  AURIGASQL_TEST_PG_DSN=postgresql://user:pw@host:port/db
  AURIGASQL_TEST_MYSQL_DSN=mysql://user:pw@host:port/db
Each database needs a gender(id) primary key and a table whose gender_id references it
(the BIRD superhero schema works).
"""
import os
import tempfile
import unittest
from pathlib import Path

import duckdb

from api.handlers import _source_schema_text
from data.models import DataSource
from data.schema_text import schema_ddl

HERO_FK = "FOREIGN KEY (gender_id) REFERENCES gender(id)"


class SchemaDdlTests(unittest.TestCase):
    def test_builds_create_table_with_keys_for_the_default_schema(self):
        text = schema_ddl(
            columns=[
                ("public", "gender", "id", "integer"),
                ("public", "gender", "gender", "text"),
                ("public", "hero", "id", "integer"),
                ("public", "hero", "gender_id", "integer"),
            ],
            primary_keys=[("public", "gender", "id"), ("public", "hero", "id")],
            foreign_keys=[("public", "hero", "hero_gender_fk", "gender_id", "public", "gender", "id")],
            default_schema="public",
        )

        self.assertEqual(
            text,
            "CREATE TABLE gender (\n"
            "  id integer,\n"
            "  gender text,\n"
            "  PRIMARY KEY (id)\n"
            ");\n\n"
            "CREATE TABLE hero (\n"
            "  id integer,\n"
            "  gender_id integer,\n"
            "  PRIMARY KEY (id),\n"
            "  FOREIGN KEY (gender_id) REFERENCES gender(id)\n"
            ");",
        )

    def test_qualifies_and_quotes_names_outside_the_default_schema(self):
        text = schema_ddl(
            columns=[("sales", "order line", "id", "integer")],
            primary_keys=[],
            foreign_keys=[("sales", "order line", "fk", "id", "public", "orders", "id")],
            default_schema="public",
        )

        self.assertIn('CREATE TABLE sales."order line" (', text)
        self.assertIn("FOREIGN KEY (id) REFERENCES orders(id)", text)

    def test_multi_column_keys_stay_together(self):
        text = schema_ddl(
            columns=[("main", "line", "order_id", "INTEGER"), ("main", "line", "n", "INTEGER")],
            primary_keys=[("main", "line", "order_id"), ("main", "line", "n")],
            foreign_keys=[],
            default_schema="main",
        )

        self.assertIn("PRIMARY KEY (order_id, n)", text)


class DuckDbSchemaTextTests(unittest.TestCase):
    def test_duckdb_schema_includes_real_primary_and_foreign_keys(self):
        path = Path(tempfile.mkdtemp()) / "heroes.duckdb"
        with duckdb.connect(str(path)) as conn:
            conn.execute("CREATE TABLE gender (id INTEGER PRIMARY KEY, gender TEXT)")
            conn.execute("CREATE TABLE hero (id INTEGER PRIMARY KEY, gender_id INTEGER REFERENCES gender(id))")
        source = DataSource(id="connection:heroes", source_group="user_connection", engine="duckdb",
                            display_name="heroes", ready=True, source_type="user_connection", db_path=path)

        text = _source_schema_text(source)

        self.assertIn("CREATE TABLE hero (", text)
        self.assertIn("PRIMARY KEY (id)", text)
        self.assertIn(HERO_FK, text)


@unittest.skipUnless(os.getenv("AURIGASQL_TEST_PG_DSN"), "set AURIGASQL_TEST_PG_DSN to run")
class PostgresSchemaTextTests(unittest.TestCase):
    def test_postgres_schema_includes_real_foreign_keys(self):
        source = DataSource(id="connection:pg", source_group="user_connection", engine="postgres",
                            display_name="pg", ready=True, source_type="user_connection",
                            dsn=os.environ["AURIGASQL_TEST_PG_DSN"])
        text = _source_schema_text(source)
        self.assertIn("PRIMARY KEY (id)", text)
        self.assertIn(HERO_FK, text)


@unittest.skipUnless(os.getenv("AURIGASQL_TEST_MYSQL_DSN"), "set AURIGASQL_TEST_MYSQL_DSN to run")
class MySqlSchemaTextTests(unittest.TestCase):
    def test_mysql_schema_includes_real_foreign_keys(self):
        source = DataSource(id="connection:my", source_group="user_connection", engine="mysql",
                            display_name="my", ready=True, source_type="user_connection",
                            dsn=os.environ["AURIGASQL_TEST_MYSQL_DSN"])
        text = _source_schema_text(source)
        self.assertIn("PRIMARY KEY (id)", text)
        self.assertIn(HERO_FK, text)


if __name__ == "__main__":
    unittest.main()
