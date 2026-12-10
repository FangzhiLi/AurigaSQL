"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import os
import re
import unittest
from unittest import mock

from fastapi.routing import APIWebSocketRoute
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from api import auth
from api.app import create_app
from multi_user import MultiUserServer

# Adding a path here makes it readable by anyone who can reach the server.
PUBLIC = {("GET", "/health"), ("GET", "/auth/me"), ("POST", "/auth/login")}


def all_routes(routes):
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from all_routes(included.routes)
        else:
            yield route


class LoginRequiredTests(MultiUserServer, unittest.TestCase):
    def test_every_other_route_needs_a_login(self):
        client = self.anonymous()
        checked = 0
        for route in all_routes(self.app.routes):
            path = re.sub(r"\{[^}]+\}", "x", route.path)
            if isinstance(route, APIWebSocketRoute):
                with self.assertRaises(WebSocketDisconnect), client.websocket_connect(path):
                    pass
                checked += 1
                continue
            for method in getattr(route, "methods", None) or {"GET"}:
                if (method, route.path) in PUBLIC or method == "HEAD":
                    continue
                with self.subTest(method=method, path=route.path):
                    self.assertEqual(client.request(method, path).status_code, 401)
                    checked += 1
        self.assertGreater(checked, 35)
        self.assertEqual(client.get("/not-a-route").status_code, 401)
        self.assertEqual(client.get("/openapi.json").status_code, 401)

    def test_login_states(self):
        client = self.anonymous()
        self.assertEqual(client.get("/auth/me").json(), {"multi_user": True, "user": None, "admin": False, "admin_available": True})
        self.assertEqual(client.post("/auth/login", json={"name": " "}).status_code, 400)
        response = client.post("/auth/login", json={"name": "Alex Chen"})
        self.assertEqual(response.json()["user"]["name"], "Alex Chen")
        cookie = response.headers["set-cookie"].lower()
        for part in ("httponly", "samesite=strict", "max-age=7776000"):
            self.assertIn(part, cookie)
        self.assertNotIn("secure", cookie)
        other = self.anonymous()
        self.assertEqual(other.post("/auth/login", json={"name": "alex chen"}).json(), {"status": "exists", "name": "Alex Chen"})
        self.assertIsNone(other.get("/auth/me").json()["user"])
        self.assertEqual(other.get("/models").status_code, 401)
        self.assertEqual(client.post("/auth/logout").status_code, 200)
        self.assertEqual(client.get("/models").status_code, 401)

    def test_cookie_is_secure_behind_https(self):
        response = self.anonymous().post("/auth/login", json={"name": "Alex"}, headers={"x-forwarded-proto": "https"})
        self.assertIn("secure", response.headers["set-cookie"].lower())

    def test_switching_user_ends_the_previous_login(self):
        client = self.client("Alex")
        old = client.cookies["aurigasql_login"]
        self.assertEqual(client.post("/auth/login", json={"name": "Priya"}).json()["status"], "ok")
        self.assertEqual(client.get("/auth/me").json()["user"]["name"], "Priya")
        stale = self.anonymous()
        stale.cookies.set("aurigasql_login", old)
        self.assertEqual(stale.get("/models").status_code, 401)

    def test_a_tab_opened_as_someone_else_is_signed_out(self):
        client = self.client("Alex")
        alex = client.get("/auth/me").json()["user"]["id"]
        self.assertEqual(client.get("/models", headers={"x-aurigasql-user": alex}).status_code, 200)
        with client.websocket_connect(f"/ws?user={alex}"):
            pass
        client.post("/auth/login", json={"name": "Priya"})
        stale = client.put("/workspace/chats/a", json={"id": "a"}, headers={"x-aurigasql-user": alex})
        self.assertEqual(stale.status_code, 401)
        self.assertEqual(client.get("/workspace").json()["chats"], [])
        with self.assertRaises(WebSocketDisconnect), client.websocket_connect(f"/ws?user={alex}"):
            pass

    def test_an_event_socket_that_opens_during_a_sign_out_is_closed(self):
        client = self.client("Alex")
        with mock.patch.object(auth, "still_signed_in", return_value=False), client.websocket_connect("/ws") as ws:
            with self.assertRaises(WebSocketDisconnect) as closed:
                ws.receive_text()
        self.assertEqual(closed.exception.code, 1008)
        self.assertFalse(auth._sockets)

    def test_rename(self):
        alex, _ = self.client("Alex"), self.client("Priya")
        self.assertEqual(alex.patch("/auth/me", json={"name": "PRIYA"}).status_code, 409)
        self.assertEqual(alex.patch("/auth/me", json={"name": "Sasha"}).json()["user"]["name"], "Sasha")
        self.assertEqual(alex.get("/auth/me").json()["user"]["name"], "Sasha")

    def test_admin_code(self):
        alex = self.client("Alex")
        self.assertEqual(alex.post("/auth/admin", json={"code": "nope"}).status_code, 403)
        self.assertFalse(alex.get("/auth/me").json()["admin"])
        self.assertEqual(alex.post("/auth/admin", json={"code": "sesame"}).status_code, 200)
        self.assertTrue(alex.get("/auth/me").json()["admin"])
        self.assertFalse(self.client("Alex").get("/auth/me").json()["admin"])
        with mock.patch.dict(os.environ, {"AURIGASQL_ADMIN_CODE": ""}):
            self.assertEqual(alex.post("/auth/admin", json={"code": ""}).status_code, 409)

    def test_other_origins_are_refused(self):
        alex = self.client("Alex")
        self.assertEqual(alex.get("/models", headers={"origin": "http://testserver"}).status_code, 200)
        for origin in ("https://evil.example", "null", "http://localhost:5173"):
            with self.subTest(origin=origin):
                self.assertEqual(alex.post("/cancel", json={"task_id": "x"}, headers={"origin": origin}).status_code, 403)
                with self.assertRaises(WebSocketDisconnect), alex.websocket_connect("/ws", headers={"origin": origin}):
                    pass
        with mock.patch.dict(os.environ, {"AURIGASQL_PUBLIC_URL": "https://sql.example/"}):
            self.assertEqual(alex.get("/models", headers={"origin": "https://sql.example"}).status_code, 200)

    def test_signing_out_closes_an_open_socket(self):
        with TestClient(self.app) as client:
            client.post("/auth/login", json={"name": "Alex"})
            with client.websocket_connect("/ws") as ws:
                ws.send_json({"op": "subscribe", "task_id": "gone", "after": -1})
                self.assertEqual(ws.receive_json()["type"], "not_found")
                client.post("/auth/logout")
                with self.assertRaises(WebSocketDisconnect) as ctx:
                    ws.receive_json()
                self.assertEqual(ctx.exception.code, 1008)


class FrontendTests(MultiUserServer, unittest.TestCase):
    def frontend_dir(self):
        dist = self.root / "dist"
        (dist / "assets").mkdir(parents=True)
        (dist / "index.html").write_text("<!doctype html><html><head><title>A</title></head></html>")
        (dist / "assets" / "app.js").write_text("run()")
        (self.root / "secret.txt").write_text("secret")
        return dist

    def test_the_page_loads_before_signing_in_and_nothing_else_does(self):
        client = self.anonymous()
        for path in ("/", "/index.html"):
            page = client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn('<meta name="aurigasql-server"', page.text)
        self.assertEqual(client.get("/assets/app.js").text, "run()")
        for path in ("/models", "/assets/other.js", "/assets/../../secret.txt", "/assets/..%2f..%2fsecret.txt", "/%2e%2e/secret.txt"):
            with self.subTest(path=path):
                self.assertEqual(client.get(path).status_code, 401)
        self.assertEqual(client.post("/").status_code, 401)
        # A new build has new file names, and works without a restart.
        (self.root / "dist" / "assets" / "app-2.js").write_text("run(2)")
        self.assertEqual(client.get("/assets/app-2.js").text, "run(2)")
        alex = self.client("Alex")
        self.assertEqual(alex.get("/models").json()["models"], [])
        self.assertEqual(alex.get("/assets/..%2f..%2fsecret.txt").status_code, 404)


class SingleUserTests(unittest.TestCase):
    def test_nothing_needs_a_login(self):
        with mock.patch.dict(os.environ, {"AURIGASQL_MULTI_USER": ""}):
            client = TestClient(create_app())
            self.assertEqual(client.get("/auth/me").json()["multi_user"], False)
            self.assertEqual(client.get("/models").status_code, 200)
            self.assertEqual(client.post("/auth/login", json={"name": "Alex"}).status_code, 409)


if __name__ == "__main__":
    unittest.main()
