"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests."""
import unittest
from types import SimpleNamespace

import httpx
import litellm

from shared.llm_compat import completion_text, friendly_llm_error, llm_call_kwargs


def _response(content):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _http(status):
    return httpx.Response(status, request=httpx.Request("POST", "https://example.test/v1/chat/completions"))


class CompletionTextTests(unittest.TestCase):
    def test_none_content_from_a_thinking_model_is_empty_text(self):
        self.assertEqual(completion_text(_response(None)), "")

    def test_text_is_stripped(self):
        self.assertEqual(completion_text(_response("  OK\n")), "OK")


class LlmCallKwargsTests(unittest.TestCase):
    def test_every_call_drops_params_the_model_rejects(self):
        for model in ("openai/gpt-6.2-sol", "openai/glm-5.3", "claude-opus-5-5", "gemini/gemini-3.8-flash"):
            self.assertTrue(llm_call_kwargs(model)["drop_params"], model)

    def test_side_calls_ask_reasoning_models_to_think_less(self):
        self.assertEqual(llm_call_kwargs("gemini/gemini-3.1-pro-preview", side_call=True)["reasoning_effort"], "low")
        self.assertEqual(llm_call_kwargs("openai/gpt-6.2-sol", side_call=True)["reasoning_effort"], "low")

    def test_agent_calls_keep_the_model_default_reasoning(self):
        self.assertNotIn("reasoning_effort", llm_call_kwargs("gemini/gemini-3.1-pro-preview"))

    def test_side_calls_leave_unknown_models_alone(self):
        # LiteLLM does not know these models; guessing a flag for an OpenAI-compatible server is risky.
        kwargs = llm_call_kwargs("openai/Qwen3-1.7B-Q4_K_M", side_call=True)
        self.assertNotIn("reasoning_effort", kwargs)
        self.assertNotIn("extra_body", kwargs)

    def test_side_calls_turn_off_glm_thinking(self):
        # GLM thinks for 190-510 tokens on a 6-word title; Z.ai accepts thinking.type=disabled.
        kwargs = llm_call_kwargs("openai/glm-5.3", side_call=True)
        self.assertEqual(kwargs["extra_body"], {"thinking": {"type": "disabled"}})
        self.assertNotIn("reasoning_effort", kwargs)

    def test_agent_calls_keep_glm_thinking(self):
        self.assertNotIn("extra_body", llm_call_kwargs("openai/glm-5.3"))

    def test_side_calls_never_turn_on_anthropic_thinking(self):
        # For Claude, reasoning_effort enables extended thinking with a budget above small max_tokens.
        self.assertNotIn("reasoning_effort", llm_call_kwargs("claude-opus-5-5", side_call=True))
        self.assertNotIn("reasoning_effort", llm_call_kwargs("anthropic/claude-sonnet-5", side_call=True))


class FriendlyErrorTests(unittest.TestCase):
    def test_rejected_key(self):
        exc = litellm.AuthenticationError(
            "AuthenticationError: OpenAIException - Incorrect API key provided: sk-test***1234.", "openai", "gpt-5.4"
        )
        self.assertEqual(
            friendly_llm_error(exc, provider="openai", model="openai/gpt-5.4"),
            "OpenAI rejected the API key. Check that it is copied in full and still active.",
        )

    def test_xai_reports_a_bad_key_as_bad_request(self):
        exc = litellm.BadRequestError(
            'XaiException - {"code":"invalid-argument","error":"Incorrect API key provided. You can obtain an API key from https://console.x.ai."}',
            "grok-4.7",
            "xai",
        )
        self.assertEqual(
            friendly_llm_error(exc, provider="xai", model="xai/grok-4.7"),
            "xAI rejected the API key. Check that it is copied in full and still active.",
        )

    def test_unknown_model(self):
        exc = litellm.NotFoundError("NotFoundError: GeminiException - models/gemini-9 is not found", "gemini-9", "gemini")
        self.assertEqual(
            friendly_llm_error(exc, provider="gemini", model="gemini/gemini-9"),
            'Gemini could not find the model "gemini-9". It may be misspelled, retired, or not available to your account.',
        )

    def test_permission_denied(self):
        exc = litellm.PermissionDeniedError("PermissionDeniedError: no access", "anthropic", "claude-opus-5-5", _http(403))
        self.assertEqual(
            friendly_llm_error(exc, provider="anthropic", model="claude-opus-5-5"),
            'This API key is not allowed to use "claude-opus-5-5" on Anthropic. Check the key\'s permissions or your plan.',
        )

    def test_rate_limit(self):
        exc = litellm.RateLimitError("RateLimitError: quota exceeded", "gemini", "gemini-4-carbon")
        self.assertEqual(
            friendly_llm_error(exc, provider="gemini", model="gemini/gemini-4-carbon"),
            "Gemini rate limit or quota reached. Wait a minute and try again, or check your plan's usage limits.",
        )

    def test_timeout_is_not_reported_as_unreachable(self):
        exc = litellm.Timeout("Request timed out after 45s", "glm-5.4", "openai")
        self.assertEqual(
            friendly_llm_error(exc, provider="zai", model="openai/glm-5.4"),
            "Z.ai did not respond in time. Check your network connection and try again.",
        )

    def test_unreachable_endpoint_names_the_url(self):
        exc = litellm.APIConnectionError("Connection error: [Errno 111] Connection refused", "openai", "Qwen3")
        self.assertEqual(
            friendly_llm_error(exc, provider="other", model="openai/Qwen3", api_base="http://127.0.0.1:6021/v1"),
            "Could not reach http://127.0.0.1:6021/v1. Check the endpoint URL and your network connection.",
        )

    def test_openai_style_connection_failure_is_unreachable_not_an_outage(self):
        # LiteLLM wraps a refused connection to an OpenAI-compatible URL as a 500.
        exc = litellm.InternalServerError("InternalServerError: OpenAIException - Connection error.", "openai", "gpt-6.2-sol")
        self.assertEqual(
            friendly_llm_error(exc, provider="other", model="openai/gpt-6.2-sol", api_base="http://127.0.0.1:8317/v1"),
            "Could not reach http://127.0.0.1:8317/v1. Check the endpoint URL and your network connection.",
        )

    def test_provider_outage(self):
        exc = litellm.ServiceUnavailableError("ServiceUnavailableError: overloaded", "anthropic", "claude-opus-5-5")
        self.assertEqual(
            friendly_llm_error(exc, provider="anthropic", model="claude-opus-5-5"),
            "Anthropic is having trouble right now. Try again in a moment.",
        )

    def test_context_window(self):
        exc = litellm.ContextWindowExceededError("prompt is too long: 250000 tokens", "gpt-5.4", "openai")
        self.assertEqual(
            friendly_llm_error(exc, provider="openai", model="openai/gpt-5.4"),
            'The conversation is too long for "gpt-5.4". Start a new chat or pick a model with a larger context window.',
        )

    def test_unsupported_setting(self):
        exc = litellm.UnsupportedParamsError("gpt-6.2-sol doesn't support temperature=0.0", "openai", "gpt-6.2-sol")
        self.assertEqual(
            friendly_llm_error(exc, provider="openai", model="openai/gpt-6.2-sol"),
            '"gpt-6.2-sol" does not accept one of the settings AurigaSQL sends. Try a different model.',
        )

    def test_other_rejections_keep_the_provider_reason(self):
        exc = litellm.BadRequestError(
            "litellm.BadRequestError: OpenAIException - The 'gpt-6-chat-thinking' model is not supported when using Codex with a ChatGPT account.",
            "gpt-6-chat-thinking",
            "openai",
        )
        self.assertEqual(
            friendly_llm_error(exc, provider="other", model="openai/gpt-6-chat-thinking", api_base="http://127.0.0.1:8317/v1"),
            "127.0.0.1:8317 rejected the request: The 'gpt-6-chat-thinking' model is not supported when using Codex with a ChatGPT account.",
        )

    def test_provider_is_inferred_from_the_model_string(self):
        exc = litellm.AuthenticationError("bad key", "gemini", "gemini-4-carbon")
        self.assertTrue(friendly_llm_error(exc, model="gemini/gemini-4-carbon").startswith("Gemini rejected the API key."))

    def test_unexpected_errors_still_read_as_a_sentence(self):
        self.assertEqual(
            friendly_llm_error(RuntimeError("boom"), provider="openai", model="openai/gpt-5.4"),
            "Something went wrong while calling OpenAI: boom",
        )


if __name__ == "__main__":
    unittest.main()
