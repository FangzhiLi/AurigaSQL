"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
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


if __name__ == "__main__":
    unittest.main()
