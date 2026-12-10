"""Shared setup for multi-user tests: a server in multi-user mode with its data in a temp folder."""
import os
import tempfile
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from api import handlers
from api.app import create_app
from shared import config


async def _noop():
    return None


class MultiUserServer:
    """Mix into a TestCase: self.root, self.app, and self.client(name) signed in as that person."""

    admin_code = "sesame"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for patcher in (
            mock.patch.dict(os.environ, {
                "AURIGASQL_MULTI_USER": "true", "AURIGASQL_DESKTOP": "", "AURIGASQL_ADMIN_CODE": self.admin_code,
                "AURIGASQL_FRONTEND_DIR": str(self.frontend_dir()),
            }),
            mock.patch.object(config, "RUNTIME_ROOT", self.root),
            mock.patch.object(handlers, "startup_defaults", _noop),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = create_app()

    def frontend_dir(self) -> Path:
        return self.root / "no-frontend"

    def anonymous(self) -> TestClient:
        return TestClient(self.app)

    def client(self, name: str) -> TestClient:
        client = self.anonymous()
        response = client.post("/auth/login", json={"name": name, "existing_ok": True})
        assert response.json()["status"] == "ok", response.text
        return client

    def admin(self, name: str = "Admin") -> TestClient:
        client = self.client(name)
        assert client.post("/auth/admin", json={"code": self.admin_code}).status_code == 200
        return client
