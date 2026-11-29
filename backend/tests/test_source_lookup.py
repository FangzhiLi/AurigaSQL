"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from api import handlers
from data.models import DataSource


def source(id, name, engine, group="user_connection", database=None):
    return DataSource(id=id, source_group=group, engine=engine, display_name=name, ready=True,
                      source_type="demo" if group == "bird" else "user_connection",
                      database=database or name)


DEMO = source("bird:superhero", "superhero", "sqlite", group="bird")
USER_PG = source("connection:postgres-superhero", "superhero", "postgres")
USER_MYSQL = source("connection:mysql-shop", "shop", "mysql")


class SourceLookupTests(unittest.TestCase):
    def lookup(self, key, sources):
        with patch.object(handlers, "list_data_sources", return_value=sources):
            return handlers._source_for_display_name(key)

    def test_exact_id_wins_even_when_another_source_has_that_name(self):
        decoy = source("bird:x", "connection:postgres-superhero", "sqlite", group="bird")

        found = self.lookup("connection:postgres-superhero", [decoy, DEMO, USER_PG])

        self.assertEqual(found.id, USER_PG.id)

    def test_unique_name_still_resolves(self):
        self.assertEqual(self.lookup("shop", [DEMO, USER_MYSQL]).id, USER_MYSQL.id)

    def test_name_shared_by_two_sources_is_reported_instead_of_guessed(self):
        # A user connection named like a demo database used to return whichever came
        # first, so the schema panel could show another database's tables.
        with self.assertRaises(HTTPException) as caught:
            self.lookup("superhero", [DEMO, USER_PG])

        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("superhero", caught.exception.detail)

    def test_unknown_name_is_404(self):
        with self.assertRaises(HTTPException) as caught:
            self.lookup("nope", [DEMO])
        self.assertEqual(caught.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
