"""A saved API key is only ever sent to the address it was saved with, for every provider."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from api import handlers
from api.schemas import LlmConfigDraftTestRequest, LlmConfigUpdateRequest
from shared import llm_profile_store


class SavedKeyAddressTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, value in (("CONFIG_DIR", root), ("PROFILE_PATH", root / "p.json"), ("LOCK_PATH", root / "p.lock")):
            patcher = patch.object(llm_profile_store, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.store = llm_profile_store

    def _profile(self, provider="other", model="openai/m", key="saved-key", base="https://relay.example/v1"):
        return self.store.create_profile(
            label=model, provider=provider, model=model, api_key=key, api_base=base, enabled=True
        )

    def _draft_key(self, **request):
        """The key the connection test would send, or None if the request was refused before anything was sent."""
        seen = {}

        def fake(provider, model, key, base, **_):
            seen["key"] = key
            return True, "ok", "", False

        with patch("api.handlers._test_profile_connection", fake):
            try:
                asyncio.run(handlers.test_llm_config_draft(LlmConfigDraftTestRequest(**request)))
            except HTTPException as exc:
                self.assertEqual(exc.status_code, 400)
                self.assertIn(exc.detail, ("api_key is required", "api_key or api_base is required"))
                self.assertNotIn("key", seen)
                return None
        return seen["key"]

    # --- the rule itself -------------------------------------------------

    def test_same_address_reuses_key(self):
        from shared.llm_profile_store import reusable_saved_key
        p = self._profile()
        self.assertEqual(reusable_saved_key(p, "other", "https://relay.example/v1"), "saved-key")
        self.assertEqual(reusable_saved_key(p, "other", " https://RELAY.example/v1/ "), "saved-key")

    def test_other_address_gets_no_key(self):
        from shared.llm_profile_store import reusable_saved_key
        p = self._profile()
        self.assertEqual(reusable_saved_key(p, "other", "https://evil.example/v1"), "")
        self.assertEqual(reusable_saved_key(p, "other", "https://relay.example/v2"), "")
        self.assertEqual(reusable_saved_key(p, "other", "http://relay.example/v1"), "")
        self.assertEqual(reusable_saved_key(p, "other", ""), "")

    def test_other_provider_gets_no_key(self):
        from shared.llm_profile_store import reusable_saved_key
        p = self._profile()
        self.assertEqual(reusable_saved_key(p, "openai", "https://relay.example/v1"), "")
        self.assertEqual(reusable_saved_key(None, "other", "https://relay.example/v1"), "")

    def test_default_endpoint_profile_keeps_key_only_on_default(self):
        from shared.llm_profile_store import reusable_saved_key
        p = self._profile(provider="openai", model="openai/gpt-6.2-sol", base="")
        self.assertEqual(reusable_saved_key(p, "openai", ""), "saved-key")
        self.assertEqual(reusable_saved_key(p, "openai", "  "), "saved-key")
        self.assertEqual(reusable_saved_key(p, "openai", "https://evil.example/v1"), "")

    def test_ollama_keeps_its_own_address_rules(self):
        from shared.llm_profile_store import reusable_saved_key
        p = self._profile(provider="ollama", model="ollama_chat/qwen3:8b", base="http://127.0.0.1:11434")
        self.assertEqual(reusable_saved_key(p, "ollama", "http://localhost:11434/api/"), "saved-key")
        self.assertEqual(reusable_saved_key(p, "ollama", "http://gpu-box:11434"), "")

    def test_model_routed_to_another_service_gets_no_key(self):
        # LiteLLM picks the host from the model prefix for some routes (replicate/, anthropic/, ...),
        # ignoring api_base, so the same endpoint is not enough.
        from shared.llm_profile_store import reusable_saved_key
        p = self._profile()
        self.assertEqual(reusable_saved_key(p, "other", "https://relay.example/v1", model="openai/other-model"), "saved-key")
        self.assertEqual(reusable_saved_key(p, "other", "https://relay.example/v1", model="replicate/x"), "")
        self.assertEqual(reusable_saved_key(p, "other", "https://relay.example/v1", model="OPENAI/m"), "saved-key")
        a = self._profile(provider="anthropic", model="claude-opus-5-5", base="")
        self.assertEqual(reusable_saved_key(a, "anthropic", "", model="claude-sonnet-5-5"), "saved-key")
        self.assertEqual(reusable_saved_key(a, "anthropic", "", model="gemini/x"), "")

    def test_compatible_profile_without_endpoint_needs_the_same_model(self):
        # No endpoint and no prefix: LiteLLM guesses the host from the model name (claude-* -> Anthropic).
        from shared.llm_profile_store import reusable_saved_key
        p = self._profile(model="gpt-4o", base="")
        self.assertEqual(reusable_saved_key(p, "other", "", model="gpt-4o"), "saved-key")
        self.assertEqual(reusable_saved_key(p, "other", "", model="claude-haiku-4-5"), "")
        self.assertEqual(reusable_saved_key(p, "other", "", model="command-nightly"), "")

    # --- connection test (draft) -----------------------------------------

    def test_draft_test_does_not_send_saved_key_to_new_endpoint(self):
        p = self._profile()
        self.assertEqual(self._draft_key(provider="other", profile_id=p.id, model="openai/m",
                                         api_base="https://evil.example/v1", api_key="****"), "")

    def test_draft_test_for_keyed_provider_at_new_endpoint_is_refused(self):
        for provider, model in (("zai", "openai/glm"), ("kimi", "openai/kimi"), ("minimax", "minimax/m"),
                                ("xai", "xai/grok"), ("openai", "openai/gpt-6.2-sol")):
            p = self._profile(provider=provider, model=model)
            self.assertIsNone(self._draft_key(provider=provider, profile_id=p.id, model=model,
                                              api_base="https://evil.example/v1", api_key="****"), provider)

    def test_draft_test_reuses_key_for_unchanged_endpoint(self):
        p = self._profile()
        self.assertEqual(self._draft_key(provider="other", profile_id=p.id, model="openai/m",
                                         api_base="https://relay.example/v1/"), "saved-key")
        self.assertEqual(self._draft_key(provider="other", profile_id=p.id, model="openai/m"), "saved-key")

    def test_draft_test_cannot_point_a_saved_key_elsewhere_by_changing_provider(self):
        p = self._profile(provider="openai", model="openai/gpt-6.2-sol", base="")
        self.assertEqual(self._draft_key(provider="other", profile_id=p.id, model="openai/x",
                                         api_base="https://evil.example/v1"), "")
        self.assertIsNone(self._draft_key(provider="other", profile_id=p.id, model="openai/x"))

    def test_draft_test_typed_key_is_sent_to_new_endpoint(self):
        p = self._profile()
        self.assertEqual(self._draft_key(provider="other", profile_id=p.id, model="openai/m",
                                         api_base="https://new.example/v1", api_key="typed"), "typed")

    def test_draft_test_with_model_routed_elsewhere_gets_no_key(self):
        p = self._profile()
        self.assertEqual(self._draft_key(provider="other", profile_id=p.id, model="replicate/x"), "")
        self.assertEqual(self._draft_key(provider="other", profile_id=p.id, model="openai/m2"), "saved-key")

    # --- saving an edit ----------------------------------------------------

    def test_update_new_endpoint_without_key_clears_saved_key(self):
        p = self._profile()
        asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(api_base="https://other.example/v1")))
        got = self.store.get_user_profile(p.id)
        self.assertEqual((got.api_key, got.api_base), ("", "https://other.example/v1"))

    def test_update_new_endpoint_for_keyed_provider_needs_key_and_keeps_old_one(self):
        p = self._profile(provider="zai", model="openai/glm")
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(api_base="https://other.example/v1")))
        self.assertEqual(ctx.exception.detail, "api_key is required")
        got = self.store.get_user_profile(p.id)
        self.assertEqual((got.api_key, got.api_base), ("saved-key", "https://relay.example/v1"))

    def test_update_new_endpoint_with_new_key_saves_both(self):
        p = self._profile(provider="zai", model="openai/glm")
        asyncio.run(handlers.update_llm_config(
            p.id, LlmConfigUpdateRequest(api_base="https://other.example/v1", api_key="new-key")))
        got = self.store.get_user_profile(p.id)
        self.assertEqual((got.api_key, got.api_base), ("new-key", "https://other.example/v1"))

    def test_update_same_endpoint_keeps_key(self):
        p = self._profile(provider="zai", model="openai/glm")
        asyncio.run(handlers.update_llm_config(
            p.id, LlmConfigUpdateRequest(label="renamed", model="openai/glm-2", api_base="https://relay.example/v1/")))
        asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(label="again", api_key="****")))
        got = self.store.get_user_profile(p.id)
        self.assertEqual((got.label, got.model, got.api_key), ("again", "openai/glm-2", "saved-key"))

    def test_update_model_routed_elsewhere_drops_key(self):
        p = self._profile()
        asyncio.run(handlers.update_llm_config(p.id, LlmConfigUpdateRequest(model="replicate/x")))
        got = self.store.get_user_profile(p.id)
        self.assertEqual((got.api_key, got.model), ("", "replicate/x"))


if __name__ == "__main__":
    unittest.main()
