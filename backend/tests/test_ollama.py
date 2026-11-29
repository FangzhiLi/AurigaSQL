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


if __name__ == "__main__":
    unittest.main()
