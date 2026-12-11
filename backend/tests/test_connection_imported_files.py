"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from data.connections import user


def make_sqlite(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    return path


class ImportedFileCleanupTests(unittest.TestCase):
    def setUp(self):
        root = Path(tempfile.mkdtemp())
        self.config = root / "config"
        self.imports = self.config / "imported_databases"
        self.outside = root / "user-files"
        for name, value in {
            "CONFIG_DIR": self.config,
            "CONNECTIONS_PATH": self.config / "user_connections.json",
            "LOCK_PATH": self.config / "user_connections.lock",
            "IMPORTED_DATABASES_DIR": self.imports,
        }.items():
            patcher = patch.object(user, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # ensure_config_dir() reads CONFIG_DIR from the module.
        self.config.mkdir(parents=True)

    def test_deleting_a_connection_removes_its_uploaded_file(self):
        uploaded = make_sqlite(self.imports / "abc123-sales.sqlite")
        conn = user.create_connection(name="sales", engine="sqlite", path=str(uploaded))

        user.delete_connection(conn.id)

        self.assertFalse(uploaded.exists())

    def test_deleting_a_connection_keeps_a_file_the_user_pointed_at(self):
        own_file = make_sqlite(self.outside / "sales.sqlite")
        conn = user.create_connection(name="sales", engine="sqlite", path=str(own_file))

        user.delete_connection(conn.id)

        self.assertTrue(own_file.exists())

    def test_uploaded_file_shared_by_another_connection_is_kept(self):
        uploaded = make_sqlite(self.imports / "abc123-sales.sqlite")
        first = user.create_connection(name="sales", engine="sqlite", path=str(uploaded))
        user.create_connection(name="sales copy", engine="sqlite", path=str(uploaded))

        user.delete_connection(first.id)

        self.assertTrue(uploaded.exists())

    def test_replacing_the_file_removes_the_previous_upload(self):
        old = make_sqlite(self.imports / "abc123-sales.sqlite")
        new = make_sqlite(self.imports / "def456-sales.sqlite")
        conn = user.create_connection(name="sales", engine="sqlite", path=str(old))

        user.update_connection(conn.id, path=str(new))

        self.assertFalse(old.exists())
        self.assertTrue(new.exists())


if __name__ == "__main__":
    unittest.main()
