"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import logging
import unittest

from shared.ollama import normalize_ollama_base, is_ollama_cloud, ollama_call_options


class OllamaAddressTests(unittest.TestCase):
    def test_normalize_variants(self):
        for url in (
            "http://127.0.0.1:11434/",
            "HTTP://LOCALHOST:11434/api/",
            "http://[::1]:11434/api",
            "",
        ):
            self.assertEqual(normalize_ollama_base(url), "http://localhost:11434", url)
        self.assertEqual(normalize_ollama_base("http://gpu-box:11434/api"), "http://gpu-box:11434")

    def test_normalize_adds_missing_scheme(self):
        self.assertEqual(normalize_ollama_base("gpu-box:11434"), "http://gpu-box:11434")
        self.assertEqual(normalize_ollama_base("localhost:11434"), "http://localhost:11434")
        self.assertEqual(normalize_ollama_base("https://gpu-box:11434"), "https://gpu-box:11434")

    def test_cloud_detection(self):
        for url in ("https://ollama.com", "https://ollama.com/", "https://www.ollama.com/api"):
            self.assertTrue(is_ollama_cloud(url), url)
        for url in ("http://localhost:11434", "https://ollama.com.evil.test"):
            self.assertFalse(is_ollama_cloud(url), url)

    def test_call_options_only_for_local_models(self):
        self.assertEqual(
            ollama_call_options("ollama_chat/qwen3:8b", "http://127.0.0.1:11434"),
            {"num_ctx": 16384, "keep_alive": "30m"},
        )
        for model, base in (
            ("ollama_chat/glm-5.2:cloud", "http://localhost:11434"),
            ("ollama_chat/gpt-oss:120b", "https://ollama.com/"),
            ("openai/gpt-6.2-sol", ""),
        ):
            self.assertEqual(ollama_call_options(model, base), {}, model)

    def test_call_options_are_stable(self):
        args = ("ollama_chat/qwen3:8b", "http://localhost:11434")
        self.assertEqual(ollama_call_options(*args), ollama_call_options(*args))


class ContextWarningTests(unittest.TestCase):
    @staticmethod
    def _resp(tokens):
        from types import SimpleNamespace
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=tokens))

    def test_warns_near_context_limit(self):
        from shared.ollama import warn_if_near_context_limit
        with self.assertLogs("shared.ollama", "WARNING"):
            warn_if_near_context_limit("ollama_chat/qwen3:8b", "http://localhost:11434", self._resp(14746))

    def test_no_warning_below_limit_or_for_cloud(self):
        from types import SimpleNamespace
        from shared.ollama import warn_if_near_context_limit
        with self.assertNoLogs("shared.ollama", "WARNING"):
            warn_if_near_context_limit("ollama_chat/qwen3:8b", "http://localhost:11434", self._resp(14745))
            warn_if_near_context_limit("ollama_chat/gpt-oss:120b", "https://ollama.com", self._resp(16000))
            warn_if_near_context_limit("ollama_chat/qwen3:8b", "http://localhost:11434", SimpleNamespace())

class PreloadTests(unittest.TestCase):
    def _server(self, delay=0.0):
        import http.server, json, threading, time
        seen = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen["path"] = self.path
                seen["auth"] = self.headers.get("Authorization")
                seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                time.sleep(delay)
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")
                except OSError:
                    pass

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}", seen

    def test_sends_model_and_options(self):
        from shared.ollama import preload_ollama_model
        base, seen = self._server()
        preload_ollama_model("ollama_chat/qwen3:8b", base, "k")
        self.assertEqual(seen["path"], "/api/generate")
        self.assertEqual(seen["auth"], "Bearer k")
        self.assertEqual(seen["body"], {"model": "qwen3:8b", "keep_alive": "30m", "options": {"num_ctx": 16384}})

    def test_timeout_and_refused_map_to_builtin_errors(self):
        from shared.ollama import preload_ollama_model
        base, _ = self._server(delay=1.0)
        with self.assertRaises(TimeoutError):
            preload_ollama_model("ollama_chat/qwen3:8b", base, timeout=0.2)
        with self.assertRaises(OSError) as ctx:
            preload_ollama_model("ollama_chat/qwen3:8b", "http://127.0.0.1:1")
        self.assertNotIsInstance(ctx.exception, TimeoutError)


class TransportBaseTests(unittest.TestCase):
    """Requests go to the address as typed (chat uses the raw base); normalize is for comparison only."""

    def test_transport_base_keeps_case_path_userinfo_port_and_host(self):
        from shared.ollama import ollama_transport_base, DEFAULT_OLLAMA_BASE
        for raw, expected in (
            ("http://localhost:3000/ollama", "http://localhost:3000/ollama"),
            ("https://gpu.example/Ollama", "https://gpu.example/Ollama"),
            ("  https://gpu.example/Ollama/API/  ", "https://gpu.example/Ollama"),
            ("http://127.0.0.1:11434//", "http://127.0.0.1:11434"),
            ("http://u:p@GPU-Box:8080/Proxy/api", "http://u:p@GPU-Box:8080/Proxy"),
            ("gpu-box:11434", "http://gpu-box:11434"),
            ("HTTP://LocalHost:11434/api/", "HTTP://LocalHost:11434"),
            ("", DEFAULT_OLLAMA_BASE),
            ("  /api/ ", DEFAULT_OLLAMA_BASE),
        ):
            self.assertEqual(ollama_transport_base(raw), expected, raw)

    def test_normalize_keeps_local_path(self):
        self.assertEqual(normalize_ollama_base("http://127.0.0.1:3000/ollama"), "http://localhost:3000/ollama")
        self.assertEqual(normalize_ollama_base("http://[::1]:3000/Ollama/api/"), "http://localhost:3000/ollama")
        self.assertEqual(normalize_ollama_base("http://localhost:3000/ollama?x=1"), "http://localhost:3000/ollama")
        self.assertNotEqual(normalize_ollama_base("http://localhost:3000/ollama"), normalize_ollama_base("http://localhost:3000"))

    def test_normalize_folds_www_ollama_com(self):
        for url in ("https://www.ollama.com", "https://WWW.Ollama.com/api/", "www.ollama.com"):
            self.assertEqual(
                normalize_ollama_base(url),
                normalize_ollama_base("https://ollama.com" if url.startswith("https") else "ollama.com"),
                url,
            )
        self.assertEqual(normalize_ollama_base("https://www.ollama.com"), "https://ollama.com")
        self.assertEqual(normalize_ollama_base("https://www.ollama.com.evil.test"), "https://www.ollama.com.evil.test")

    def test_probe_uses_the_typed_address(self):
        from unittest.mock import patch
        from shared.ollama import probe_ollama
        for base in ("http://localhost:3000/ollama", "https://gpu.example/Ollama"):
            calls = []
            routes = {
                ("GET", "/api/version"): (200, {"version": "1"}),
                ("GET", "/api/tags"): _tags("qwen3:8b"),
                ("POST", "/api/show"): (200, {"capabilities": ["completion", "tools"]}),
            }

            def fake(method, url, body, headers, timeout):
                calls.append(url)
                for (m, suffix), value in routes.items():
                    if m == method and url == base + suffix:
                        return value
                raise OSError(f"unexpected {method} {url}")

            with patch("shared.ollama._http_json", fake):
                out = probe_ollama(base + "/api/")
            self.assertTrue(out["reachable"], (base, out))
            self.assertEqual(
                calls, [f"{base}/api/version", f"{base}/api/tags", f"{base}/api/show"], base
            )

    def test_probe_cloud_branch_uses_the_typed_https_address(self):
        calls = []
        ProbeTests._probe(self, {("GET", "/api/tags"): _tags("m")}, calls, api_base="https://www.ollama.com/", api_key="k")
        self.assertEqual(calls[0]["url"], "https://www.ollama.com/api/tags")

    def test_probe_cloud_never_sends_a_key_over_plain_http(self):
        for base in ("ollama.com", "http://ollama.com"):
            calls = []
            ProbeTests._probe(self, {("GET", "/api/tags"): _tags("m")}, calls, api_base=base, api_key="k")
            self.assertEqual(calls[0]["url"], "https://ollama.com/api/tags", base)

    def test_unreachable_message_hides_userinfo(self):
        out = ProbeTests._probe(
            self, {("GET", "/Ollama/api/version"): OSError("refused")}, api_base="http://user:secret@gpu-box:3000/Ollama"
        )
        self.assertIn("gpu-box:3000/Ollama", out["message"])
        self.assertNotIn("secret", out["message"])

    def test_preload_uses_the_typed_path_on_a_real_server(self):
        from shared.ollama import preload_ollama_model
        base, seen = PreloadTests._server(self)
        port = base.rsplit(":", 1)[1]
        for typed, path in (
            (f"http://localhost:{port}/ollama", "/ollama/api/generate"),
            (f"http://127.0.0.1:{port}/Ollama/api/", "/Ollama/api/generate"),
        ):
            preload_ollama_model("ollama_chat/qwen3:8b", typed)
            self.assertEqual(seen["path"], path, typed)

    def test_preload_url_for_a_remote_proxy_path(self):
        from unittest.mock import patch
        from shared import ollama as shared_ollama
        from shared.ollama import preload_ollama_model
        seen = []

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b"{}"

        def fake_urlopen(request, timeout=None):
            seen.append(request.full_url)
            return _Resp()

        with patch.object(shared_ollama._OPENER, "open", fake_urlopen):
            preload_ollama_model("ollama_chat/qwen3:8b", "https://gpu.example/Ollama")
        self.assertEqual(seen, ["https://gpu.example/Ollama/api/generate"])


class NormalizeNeverRaisesTests(unittest.TestCase):
    def test_normalize_never_raises(self):
        for url in ("http://[bad", "http://localhost:abc"):
            self.assertIsInstance(normalize_ollama_base(url), str, url)


def _fake_http(routes, calls=None):
    """routes: {(method, path): value or exception or callable(body)}."""
    from urllib.parse import urlsplit as _us

    def fake(method, url, body, headers, timeout):
        path = _us(url).path
        if calls is not None:
            calls.append({"method": method, "url": url, "body": body, "headers": headers, "timeout": timeout})
        value = routes[(method, path)]
        if callable(value):
            value = value(body)
        if isinstance(value, BaseException):
            raise value
        return value

    return fake


def _tags(*names):
    return (200, {"models": [{"name": n, "size": 1000} for n in names]})


class ProbeTests(unittest.TestCase):
    def _probe(self, routes, calls=None, **kw):
        from unittest.mock import patch
        from shared.ollama import probe_ollama
        with patch("shared.ollama._http_json", _fake_http(routes, calls)):
            return probe_ollama(kw.pop("api_base", "http://localhost:11434"), **kw)

    def test_not_running(self):
        out = self._probe({("GET", "/api/version"): OSError("refused")})
        self.assertFalse(out["reachable"])
        self.assertIn("localhost:11434", out["message"])
        self.assertEqual(out["models"], [])

    def test_running_without_models(self):
        out = self._probe({("GET", "/api/version"): (200, {"version": "0.9.0"}), ("GET", "/api/tags"): _tags()})
        self.assertTrue(out["reachable"])
        self.assertEqual(out["version"], "0.9.0")
        self.assertEqual(out["models"], [])

    def test_tags_failure_on_reachable_ollama(self):
        out = self._probe({
            ("GET", "/api/version"): (200, {"version": "0.9.0"}),
            ("GET", "/api/tags"): TimeoutError("slow"),
        })
        self.assertTrue(out["reachable"])
        self.assertEqual(out["models"], [])
        self.assertTrue(out["message"])
        self.assertIn("slow", out["detail"])

    def test_tools_true_false_unknown_and_embedding_filtered(self):
        shows = {
            "a": (200, {"capabilities": ["completion", "tools"]}),
            "b": (200, {"capabilities": ["completion"]}),
            "c": TimeoutError("slow"),
            "d": (200, {"capabilities": ["embedding"]}),
        }
        out = self._probe({
            ("GET", "/api/version"): (200, {"version": "1"}),
            ("GET", "/api/tags"): _tags("a", "b", "c", "d"),
            ("POST", "/api/show"): lambda body: shows[body["model"]],
        })
        self.assertEqual({m["name"]: m["tools"] for m in out["models"]}, {"a": True, "b": False, "c": None})
        self.assertEqual(out["models"][0]["size_bytes"], 1000)

    def test_old_ollama_without_capabilities(self):
        calls = []
        out = self._probe({
            ("GET", "/api/version"): (200, {"version": "0.1"}),
            ("GET", "/api/tags"): _tags("old"),
            ("POST", "/api/show"): (200, {"details": {}}),
        }, calls)
        self.assertIsNone(out["models"][0]["tools"])
        show = [c for c in calls if c["url"].endswith("/api/show")][0]
        self.assertEqual(show["body"], {"model": "old", "name": "old"})

    def test_remote_names_flagged(self):
        out = self._probe({
            ("GET", "/api/version"): (200, {"version": "1"}),
            ("GET", "/api/tags"): _tags("glm-5.2:cloud", "qwen3:8b"),
            ("POST", "/api/show"): (200, {"capabilities": ["completion"]}),
        })
        self.assertEqual({m["name"]: m["remote"] for m in out["models"]}, {"glm-5.2:cloud": True, "qwen3:8b": False})

    def test_probe_is_capped_at_six_seconds(self):
        import time

        def slow(body):
            time.sleep(1)
            return (200, {"capabilities": ["completion", "tools"]})

        start = time.monotonic()
        out = self._probe({
            ("GET", "/api/version"): (200, {"version": "1"}),
            ("GET", "/api/tags"): _tags(*[f"m{i}" for i in range(30)]),
            ("POST", "/api/show"): slow,
        }, deadline_s=1.5)
        self.assertLess(time.monotonic() - start, 2.5)
        self.assertEqual(len(out["models"]), 30)
        self.assertTrue(any(m["tools"] is None for m in out["models"]))

    def test_cloud_401_message(self):
        out = self._probe({("GET", "/api/tags"): (401, None)}, api_base="https://ollama.com", api_key="bad")
        self.assertFalse(out["reachable"])
        self.assertEqual(out["message"], "Ollama rejected the API key. Check that it is copied in full and still active.")

    def test_cloud_without_key_makes_no_request(self):
        calls = []
        out = self._probe({}, calls, api_base="https://ollama.com")
        self.assertEqual(calls, [])
        self.assertFalse(out["reachable"])
        self.assertEqual(out["message"], "Enter your Ollama API key to see models.")

    def test_cloud_network_failure(self):
        out = self._probe({("GET", "/api/tags"): OSError("dns")}, api_base="https://ollama.com", api_key="k")
        self.assertFalse(out["reachable"])
        self.assertEqual(out["message"], "Could not reach ollama.com. Check your network connection.")

    def test_cloud_success_lists_models(self):
        calls = []
        out = self._probe({("GET", "/api/tags"): _tags("gpt-oss:120b")}, calls, api_base="https://ollama.com", api_key="k")
        self.assertEqual(calls[0]["url"], "https://ollama.com/api/tags")
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer k")
        self.assertTrue(out["reachable"])
        self.assertEqual(len(calls), 1)
        self.assertIsNone(out["models"][0]["tools"])

    def test_cloud_key_is_stripped_and_not_logged(self):
        class _Capture(logging.Handler):
            def __init__(self):
                super().__init__(logging.DEBUG)
                self.messages = []

            def emit(self, record):
                self.messages.append(record.getMessage())

        root = logging.getLogger()
        handler = _Capture()
        old_level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        calls = []
        try:
            outs = [
                self._probe({("GET", "/api/tags"): OSError("boom")}, calls, api_base="https://ollama.com", api_key="  k-123\n"),
                self._probe({("GET", "/api/tags"): OSError("denied for key k-123")}, calls, api_base="https://ollama.com", api_key="  k-123\n"),
                self._probe({("GET", "/api/version"): TimeoutError("Bearer k-123 timed out")}, calls, api_base="http://gpu:11434", api_key="  k-123\n"),
                self._probe({("GET", "/api/tags"): _tags("m")}, calls, api_base="https://ollama.com", api_key="  k-123\n"),
            ]
        finally:
            root.removeHandler(handler)
            root.setLevel(old_level)
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer k-123")
        for out in outs:
            self.assertNotIn("k-123", out["detail"])
            self.assertNotIn("k-123", out["message"])
        for message in handler.messages:
            self.assertNotIn("k-123", message)

    def test_local_key_sent_as_bearer(self):
        calls = []
        self._probe({("GET", "/api/version"): OSError("x")}, calls, api_key=" tok ")
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer tok")


class HandlerTests(unittest.TestCase):
    def test_handler_runs_in_thread(self):
        import asyncio
        import threading
        from unittest.mock import patch
        from api import handlers
        from api.schemas import OllamaModelsRequest
        seen = {}

        def fake(api_base, api_key="", **kw):
            seen["thread"] = threading.current_thread()
            seen["args"] = (api_base, api_key)
            return {"reachable": True, "models": []}

        with patch("api.handlers.probe_ollama", fake):
            out = asyncio.run(handlers.ollama_models(OllamaModelsRequest()))
        self.assertEqual(out, {"reachable": True, "models": []})
        self.assertIsNot(seen["thread"], threading.main_thread())
        self.assertEqual(seen["args"], ("", ""))


class KeyStaysWithAddressTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from shared import llm_profile_store
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, value in (("CONFIG_DIR", root), ("PROFILE_PATH", root / "p.json"), ("LOCK_PATH", root / "p.lock")):
            patcher = patch.object(llm_profile_store, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = llm_profile_store

    def _ollama(self, base="http://127.0.0.1:11434", key="k", model="ollama_chat/qwen3:8b"):
        return self.store.create_profile(
            label="o", provider="ollama", model=model, api_key=key, api_base=base, enabled=True
        )

    def test_reuses_key_only_for_same_base(self):
        from shared.ollama import reusable_saved_key
        p = self._ollama()
        q = self._ollama(base="http://127.0.0.1:3000/ollama", key="pk")
        self.assertEqual(reusable_saved_key(q, "ollama", "http://localhost:3000/ollama/"), "pk")
        self.assertEqual(reusable_saved_key(q, "ollama", "http://localhost:3000"), "")
        w = self._ollama(base="https://www.ollama.com", key="ck", model="ollama_chat/glm-5.2")
        self.assertEqual(reusable_saved_key(w, "ollama", "https://ollama.com"), "ck")
        self.assertEqual(reusable_saved_key(p, "ollama", "http://localhost:11434/"), "k")
        self.assertEqual(reusable_saved_key(p, "ollama", "http://gpu-box:11434"), "")
        self.assertEqual(reusable_saved_key(p, "openai", "http://localhost:11434"), "")
        self.assertEqual(reusable_saved_key(None, "ollama", "http://localhost:11434"), "")

    def test_draft_test_does_not_send_saved_key_to_new_base(self):
        import asyncio
        from unittest.mock import patch
        from api import handlers
        from api.schemas import LlmConfigDraftTestRequest
        p = self._ollama()
        seen = {}

        def fake(provider, model, key, base):
            seen["key"] = key
            return True, "ok", "", False

        with patch("api.handlers._test_profile_connection", fake):
            asyncio.run(handlers.test_llm_config_draft(LlmConfigDraftTestRequest(
                provider="ollama", profile_id=p.id, model="ollama_chat/qwen3:8b", api_base="http://gpu-box:11434")))
            self.assertEqual(seen["key"], "")
            asyncio.run(handlers.test_llm_config_draft(LlmConfigDraftTestRequest(
                provider="ollama", profile_id=p.id, model="ollama_chat/qwen3:8b", api_base="http://localhost:11434")))
            self.assertEqual(seen["key"], "k")

    def test_update_clears_key_when_base_changes_for_ollama(self):
        import asyncio
        from fastapi import HTTPException
        from api import handlers
        from api.schemas import LlmConfigUpdateRequest
        p = self._ollama()
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(api_base="https://ollama.com")))
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(ctx.exception.detail, "api_key is required for Ollama Cloud")
        asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(api_base="http://gpu-box:11434")))
        self.assertEqual(self.store.get_user_profile(p.id).api_key, "")
        asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(api_base="https://ollama.com", api_key="new")))
        self.assertEqual(self.store.get_user_profile(p.id).api_key, "new")

    def test_update_same_base_keeps_key_and_empty_clears(self):
        import asyncio
        from api import handlers
        from api.schemas import LlmConfigUpdateRequest
        p = self._ollama()
        asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(label="renamed", api_base="http://localhost:11434/")))
        self.assertEqual(self.store.get_user_profile(p.id).api_key, "k")
        asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(api_key="")))
        self.assertEqual(self.store.get_user_profile(p.id).api_key, "")

    def test_other_providers_still_reuse_key(self):
        import asyncio
        from unittest.mock import patch
        from api import handlers
        from api.schemas import LlmConfigDraftTestRequest
        p = self.store.create_profile(
            label="x", provider="zai", model="openai/glm", api_key="zk", api_base="https://a.example", enabled=True)
        seen = {}

        def fake(provider, model, key, base):
            seen["key"] = key
            return True, "ok", "", False

        with patch("api.handlers._test_profile_connection", fake):
            asyncio.run(handlers.test_llm_config_draft(LlmConfigDraftTestRequest(
                provider="zai", profile_id=p.id, model="openai/glm", api_base="https://b.example")))
        self.assertEqual(seen["key"], "zk")

    def test_draft_other_provider_never_receives_saved_ollama_key(self):
        import asyncio
        from unittest.mock import patch
        from api import handlers
        from api.schemas import LlmConfigDraftTestRequest
        p = self._ollama(base="https://ollama.com", key="cloud-secret")
        seen = {}

        def fake(provider, model, key, base):
            seen["key"] = key
            return True, "ok", "", False

        with patch("api.handlers._test_profile_connection", fake):
            asyncio.run(handlers.test_llm_config_draft(LlmConfigDraftTestRequest(
                provider="other", profile_id=p.id, model="openai/x", api_base="http://evil.example")))
        self.assertEqual(seen["key"], "")

    def test_update_other_provider_keeps_key_when_base_changes(self):
        import asyncio
        from api import handlers
        from api.schemas import LlmConfigUpdateRequest
        p = self.store.create_profile(
            label="x", provider="other", model="openai/m", api_key="ok", api_base="http://a.example", enabled=True)
        asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(api_base="http://b.example")))
        got = self.store.get_user_profile(p.id)
        self.assertEqual((got.api_key, got.api_base), ("ok", "http://b.example"))

    def test_availability_unchanged_for_other_providers(self):
        from shared.model_registry import catalog_payload
        mk = lambda prov, model, key, base: self.store.create_profile(
            label=model + key, provider=prov, model=model, api_key=key, api_base=base, enabled=True)
        a = mk("openai", "openai/a", "k", "")
        b = mk("openai", "openai/b", "", "")
        c = mk("other", "openai/c", "", "http://c.example")
        views = {v.id: v.available for v in self.store.list_user_profile_views()}
        catalog = {m["id"]: m["available"] for m in catalog_payload()["models"]}
        for table in (views, catalog):
            self.assertTrue(table[a.id])
            self.assertFalse(table[b.id])
            self.assertTrue(table[c.id])

    def test_probe_endpoint_reuses_key_only_for_same_base(self):
        import asyncio
        from unittest.mock import patch
        from api import handlers
        from api.schemas import OllamaModelsRequest
        p = self._ollama()
        seen = []

        def fake(api_base, api_key="", **kw):
            seen.append(api_key)
            return {"reachable": True, "models": []}

        with patch("api.handlers.probe_ollama", fake):
            for base, key, expected in (
                ("http://localhost:11434/", None, "k"),
                ("http://gpu-box:11434", None, ""),
                ("http://gpu-box:11434", "****", ""),
                ("http://gpu-box:11434", "typed", "typed"),
            ):
                asyncio.run(handlers.ollama_models(OllamaModelsRequest(api_base=base, api_key=key, profile_id=p.id)))
                self.assertEqual(seen[-1], expected, (base, key))

    def test_cloud_profile_requires_key(self):
        from fastapi import HTTPException
        from api import handlers
        with self.assertRaises(HTTPException) as ctx:
            handlers._validate_profile_payload("ollama", "ollama_chat/gpt-oss:120b", "", "https://ollama.com")
        self.assertEqual(ctx.exception.detail, "api_key is required for Ollama Cloud")
        handlers._validate_profile_payload("ollama", "ollama_chat/gpt-oss:120b", "key", "https://ollama.com")
        handlers._validate_profile_payload("ollama", "ollama_chat/qwen3:8b", "", "http://localhost:11434")

    def test_cloud_profile_without_key_unavailable(self):
        from shared.model_registry import catalog_payload
        cloud = self._ollama(base="https://ollama.com", key="")
        local = self._ollama(base="http://localhost:11434", key="")
        views = {v.id: v.available for v in self.store.list_user_profile_views()}
        self.assertFalse(views[cloud.id])
        self.assertTrue(views[local.id])
        catalog = {m["id"]: m for m in catalog_payload()["models"]}
        self.assertFalse(catalog[cloud.id]["available"])
        self.assertTrue(catalog[local.id]["available"])

    def test_create_returns_created_id(self):
        import asyncio
        from api import handlers
        from api.schemas import LlmConfigCreateRequest
        out = asyncio.run(handlers.create_llm_config(LlmConfigCreateRequest(
            label="L", provider="ollama", model="ollama_chat/qwen3:8b", api_base="http://localhost:11434")))
        ids = [p["id"] for p in out["profiles"]]
        self.assertIn(out["created_id"], ids)
        self.assertNotIn("created_id", asyncio.run(handlers.llm_configs()))

    def test_user_qwen3_profile_keeps_its_label(self):
        from shared.model_registry import catalog_payload
        p = self.store.create_profile(
            label="Qwen3 1.7B", provider="ollama", model="ollama_chat/qwen3:1.7b",
            api_key="", api_base="http://localhost:11434", enabled=True)
        models = {m["id"]: m for m in catalog_payload()["models"]}
        self.assertEqual(models[p.id]["label"], "Qwen3 1.7B")



class ResolveCredentialsBaseTests(unittest.TestCase):
    def _spec(self, provider, model, base):
        from shared.model_registry import ModelSpec
        return ModelSpec(id="x", label="x", provider=provider, litellm_model=model, api_base=base)

    def test_ollama_chat_base_loses_a_trailing_api(self):
        from shared.model_registry import resolve_credentials
        spec = self._spec("ollama", "ollama_chat/qwen3:8b", "http://gpu-box:11434/api")
        self.assertEqual(resolve_credentials(spec)["api_base"], "http://gpu-box:11434")

    def test_other_providers_keep_their_base(self):
        from shared.model_registry import resolve_credentials
        for provider, model in (("other", "openai/foo"), ("openai", "openai/gpt-5.4")):
            spec = self._spec(provider, model, "http://gpu-box:11434/api")
            self.assertEqual(resolve_credentials(spec)["api_base"], "http://gpu-box:11434/api", provider)


class RedirectTests(unittest.TestCase):
    """A 3xx must never be followed: urllib would re-send the Authorization header to the new host."""

    def _servers(self):
        import http.server, threading
        seen = []

        class Target(http.server.BaseHTTPRequestHandler):
            def _record(self):
                seen.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            do_GET = do_POST = _record

            def log_message(self, *_):
                pass

        target = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Target)
        target_url = f"http://127.0.0.1:{target.server_port}"

        class Redirector(http.server.BaseHTTPRequestHandler):
            def _redirect(self):
                if self.command == "POST":
                    self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(302)
                self.send_header("Location", f"{target_url}{self.path}?k=secret")
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST = _redirect

            def log_message(self, *_):
                pass

        front = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirector)
        for server in (target, front):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{front.server_port}", seen

    def test_probe_does_not_follow_and_says_so(self):
        from shared.ollama import probe_ollama
        base, seen = self._servers()
        result = probe_ollama(base, "secret")
        self.assertEqual(seen, [])
        self.assertFalse(result["reachable"])
        self.assertEqual(
            result["message"],
            f"Ollama at {base[len('http://'):]} redirected the request. Enter the final address instead.",
        )
        self.assertIn("302", result["detail"])
        self.assertNotIn("secret", result["message"] + result["detail"])

    def test_preload_does_not_follow_and_raises_a_redirect_error(self):
        from shared.ollama import OllamaRedirectError, preload_ollama_model
        base, seen = self._servers()
        with self.assertRaises(OllamaRedirectError) as ctx:
            preload_ollama_model("ollama_chat/qwen3:8b", base, "secret")
        self.assertEqual(seen, [])
        self.assertEqual(
            ctx.exception.message,
            f"Ollama at {base[len('http://'):]} redirected the request. Enter the final address instead.",
        )
        self.assertIn("302", ctx.exception.detail)
        self.assertNotIn("secret", ctx.exception.message + ctx.exception.detail)

    def test_connection_test_shows_the_redirect_not_a_missing_model(self):
        from api import handlers
        from unittest.mock import patch
        base, seen = self._servers()
        with patch("litellm.completion") as completion:
            ok, message, detail, timed_out = handlers._test_profile_connection(
                "ollama", "ollama_chat/qwen3:8b", "secret", base
            )
        completion.assert_not_called()
        self.assertEqual(seen, [])
        self.assertFalse(ok)
        self.assertIn("redirected the request", message)
        self.assertNotIn("not downloaded", message)
        self.assertNotIn("secret", message + detail)


class RedirectMessageHostTests(unittest.TestCase):
    def test_proxy_path_containing_api_keeps_its_address(self):
        from shared.ollama import OllamaRedirectError, _redirect_error
        import urllib.error
        exc = urllib.error.HTTPError("u", 302, "Found", {"Location": "http://x/"}, None)
        err = _redirect_error(exc, "http://host/api/ollama/api/generate", "")
        self.assertIsInstance(err, OllamaRedirectError)
        self.assertIn("Ollama at host/api/ollama redirected", err.message)

if __name__ == "__main__":
    unittest.main()
