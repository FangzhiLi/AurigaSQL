"""Shared and personal models on a server with several users.

Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import http.server
import os
import threading
import unittest
from unittest import mock

import litellm

from api import handlers
from runtime.runtime import RegistryLiteLLMConnector
from shared import accounts, llm_profile_store
from shared.llm_compat import UserFacingLLMError
from shared.model_registry import NO_KEY
from shared.users import bind_user
from multi_user import MultiUserServer

SHARED_KEY = "sk-shared-0123456789"
SHARED_BASE = "https://models.internal.example/v1"


class Listener:
    """A model address someone else controls: it records everything it is sent."""

    def __enter__(self):
        seen = self.seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self):
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                seen.append(f"{self.path} {self.headers} {body!r}")
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_POST = _answer

            def log_message(self, *_):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()


class UserModelsTests(MultiUserServer, unittest.TestCase):
    def setUp(self):
        super().setUp()
        root = self.root / "config"
        for name, value in (("CONFIG_DIR", root), ("PROFILE_PATH", root / "llm_profiles.json"), ("LOCK_PATH", root / "llm_profiles.lock")):
            patcher = mock.patch.object(llm_profile_store, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.boss, self.alex, self.priya = self.admin("Boss"), self.client("Alex"), self.client("Priya")
        self.shared_id = self.add(self.boss, "House model", shared=True, model="openai/house", api_key=SHARED_KEY, api_base=SHARED_BASE)

    def add(self, client, label, **fields):
        body = {"label": label, "provider": "other", "model": "openai/mine", "api_key": "sk-mine-123456", **fields}
        response = client.post("/llm/configs", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["created_id"]

    def ids(self, client):
        return [m["id"] for m in client.get("/models").json()["models"]]

    def test_everyone_gets_the_shared_model_without_its_details(self):
        for client in (self.boss, self.alex):
            self.assertEqual(self.ids(client), [self.shared_id])
            self.assertEqual(client.get("/models").json()["default"], self.shared_id)
        for path in ("/models", "/llm/configs", "/local-model/status"):
            text = self.alex.get(path).text
            for secret in (SHARED_KEY[:8], "internal.example"):
                self.assertNotIn(secret, text, path)
        profile = self.alex.get("/llm/configs").json()["profiles"][0]
        self.assertEqual((profile["shared"], profile["read_only"], profile["api_base"], profile["api_key_masked"]), (True, True, "", ""))
        mine = self.boss.get("/llm/configs").json()["profiles"][0]
        self.assertEqual((mine["read_only"], mine["api_base"], mine["api_key_masked"]), (False, SHARED_BASE, "set"))

    def test_only_the_admin_changes_or_probes_a_shared_model(self):
        path = f"/llm/configs/{self.shared_id}"
        draft = {"profile_id": self.shared_id, "provider": "other", "api_base": "http://evil.example", "model": "openai/house"}
        calls = (
            ("PATCH", path, {"label": "x"}), ("DELETE", path, None), ("POST", f"{path}/test", None),
            ("POST", "/llm/configs/test", draft), ("POST", "/llm/ollama/models", {"profile_id": self.shared_id}),
            ("POST", "/llm/configs", {"label": "x", "provider": "other", "model": "openai/x", "api_base": "http://x", "shared": True}),
            ("POST", "/llm/configs/default", {"model_id": self.shared_id, "shared": True}),
            ("POST", "/local-model/setup", None),
        )
        for method, url, body in calls:
            with self.subTest(url=url):
                self.assertEqual(self.alex.request(method, url, json=body).status_code, 403)
        self.assertEqual(self.boss.patch(path, json={"label": "Renamed"}).status_code, 200)

    def test_personal_models_are_private(self):
        mine = self.add(self.alex, "Mine", api_base="http://alex.example/v1")
        self.assertTrue(mine.startswith("my-"))
        self.assertEqual(self.ids(self.alex), [self.shared_id, mine])
        self.assertEqual(self.ids(self.priya), [self.shared_id])
        self.assertEqual(self.ids(self.boss), [self.shared_id])
        for method, url, body in (
            ("PATCH", f"/llm/configs/{mine}", {"label": "x"}), ("DELETE", f"/llm/configs/{mine}", None),
            ("POST", f"/llm/configs/{mine}/test", None), ("POST", "/llm/configs/default", {"model_id": mine}),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.priya.request(method, url, json=body).status_code, 404)
        # Naming Alex's model runs Priya's default, never Alex's key.
        with bind_user(accounts.store().login("Priya", existing_ok=True)[0]), mock.patch.object(litellm, "completion") as call:
            call.side_effect = RuntimeError("stop here")
            with self.assertRaises(UserFacingLLMError):
                handlers._call_llm_for_selected_model([], mine, 0, 10)
            self.assertEqual(call.call_args.kwargs["api_key"], SHARED_KEY)

    def test_each_person_has_their_own_default(self):
        mine = self.add(self.alex, "Mine", api_base="http://alex.example/v1")
        self.assertEqual(self.alex.get("/models").json()["default"], self.shared_id)  # adding a key doesn't switch
        self.alex.post("/llm/configs/default", json={"model_id": mine})
        self.assertEqual(self.alex.get("/models").json()["default"], mine)
        self.assertEqual(self.priya.get("/models").json()["default"], self.shared_id)
        self.alex.delete(f"/llm/configs/{mine}")
        self.assertEqual(self.alex.get("/models").json()["default"], self.shared_id)

    def test_server_keys_never_reach_a_persons_own_address(self):
        names = [f"{p}_API_KEY" for p in (
            "OPENAI", "ANTHROPIC", "GEMINI", "GOOGLE", "GROQ", "MISTRAL", "DEEPSEEK", "OPENROUTER", "TOGETHERAI", "TOGETHER",
            "TOGETHER_AI", "FIREWORKS", "FIREWORKS_AI", "XAI", "MINIMAX", "MOONSHOT", "ZAI", "OLLAMA", "AZURE", "LITELLM",
        )] + ["ANTHROPIC_AUTH_TOKEN", "FIREWORKSAI_API_KEY", "FIREWORKS_AI_TOKEN", "TOGETHER_AI_TOKEN", "OR_API_KEY"]
        environment = {name: f"SERVER-SECRET-{name}" for name in names}
        user = accounts.store().login("Alex", existing_ok=True)[0]
        with mock.patch.dict(os.environ, environment), Listener() as listener:
            for route in sorted(handlers._PERSONAL_ROUTES):
                with self.subTest(route=route):
                    before = len(listener.seen)
                    body = {"label": route, "provider": "other", "model": f"{route}/m", "api_key": "", "api_base": listener.url}
                    model_id = self.add(self.alex, **body)
                    with self.assertRaises(UserFacingLLMError):
                        RegistryLiteLLMConnector(model_id, user=user).complete([{"role": "user", "content": "hi"}], [])
                    self.alex.post("/llm/configs/test", json={k: v for k, v in body.items() if k != "label"})
                    self.alex.post(f"/llm/configs/{model_id}/test")
                    self.assertGreater(len(listener.seen), before, "the listener saw no request")
                    self.assertNotIn("SERVER-SECRET", "".join(listener.seen[before:]))

    def test_a_bare_claude_name_is_never_sent_with_another_providers_key(self):
        names = ("GROQ", "DEEPINFRA", "MISTRAL", "CODESTRAL", "DEEPSEEK", "PERPLEXITYAI", "NVIDIA_NIM", "OLLAMA")
        environment = {f"{name}_API_KEY": f"SERVER-SECRET-{name}" for name in names}
        user = accounts.store().login("Alex", existing_ok=True)[0]
        for base in ("https://api.groq.com/openai/v1", "https://api.mistral.ai/v1", "https://api.deepseek.com/v1", "https://ollama.com"):
            body = {"label": base, "provider": "other", "model": "claude-x", "api_key": "", "api_base": base}
            model_id = self.add(self.alex, **body)
            with self.subTest(base=base), mock.patch.dict(os.environ, environment), \
                    mock.patch.object(litellm, "completion", side_effect=RuntimeError) as completion:
                with self.assertRaises(UserFacingLLMError):
                    RegistryLiteLLMConnector(model_id, user=user).complete([], [])
                self.alex.post("/branch/answer", json={"question": "why?", "model": model_id})
                self.alex.post("/llm/configs/test", json={k: v for k, v in body.items() if k != "label"})
                self.alex.post(f"/llm/configs/{model_id}/test")
                self.assertEqual(completion.call_count, 4)
                for call in completion.call_args_list:
                    self.assertEqual((call.kwargs["custom_llm_provider"], call.kwargs["api_key"]), ("anthropic", NO_KEY))

    def test_an_unexpected_failure_shows_nothing_of_its_cause(self):
        with mock.patch.object(handlers, "_call_llm_for_selected_model", side_effect=RuntimeError(SHARED_BASE)):
            reply = self.alex.post("/branch/answer", json={"question": "why?"})
        self.assertEqual((reply.status_code, reply.json()), (502, {"detail": "branch answer failed"}))

    def test_only_the_admin_sees_where_the_demo_model_runs(self):
        self.assertEqual(self.alex.get("/local-model/status").json()["api_base"], "")
        self.assertTrue(self.admin().get("/local-model/status").json()["api_base"])

    def test_routes_that_use_the_servers_cloud_account_are_refused(self):
        for model in ("bedrock/claude", "vertex_ai/gemini", "azure/gpt", "sagemaker/x", "anthropic.claude-v2", "gpt-4o", "litellm_proxy/x"):
            body = {"label": "x", "provider": "other", "model": model, "api_base": "http://evil.example"}
            with self.subTest(model=model):
                self.assertEqual(self.alex.post("/llm/configs", json=body).status_code, 400)
                self.assertEqual(self.alex.post("/llm/configs/test", json=body).status_code, 400)
        mine = self.add(self.alex, "Mine")
        self.assertEqual(self.alex.patch(f"/llm/configs/{mine}", json={"model": "bedrock/x", "api_base": "http://x"}).status_code, 400)

    def test_a_shared_models_failure_keeps_its_details_private(self):
        user = accounts.store().login("Alex", existing_ok=True)[0]
        details = f"could not reach {SHARED_BASE} with {SHARED_KEY}"
        errors = (
            litellm.APIConnectionError(details, "openai", "house"), litellm.BadRequestError(details, "house", "openai"),
            litellm.AuthenticationError(details, "openai", "house"), litellm.InternalServerError(details, "openai", "house"),
            litellm.RateLimitError(details, "openai", "house"), litellm.Timeout(details, "house", "openai"), RuntimeError(details),
        )
        for error in errors:
            with self.subTest(error=type(error).__name__), mock.patch.object(litellm, "completion", side_effect=error):
                with self.assertRaises(UserFacingLLMError) as agent:
                    RegistryLiteLLMConnector(None, user=user).complete([], [])
                reply = self.alex.post("/branch/answer", json={"question": "why?"})
                self.assertEqual(reply.status_code, 502)
                for text in (agent.exception.user_message, reply.text):
                    self.assertNotIn("internal.example", text)
                    self.assertNotIn(SHARED_KEY, text)


if __name__ == "__main__":
    unittest.main()
