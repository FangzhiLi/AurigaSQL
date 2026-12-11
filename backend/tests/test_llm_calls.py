"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests.

How the backend's LLM call sites behave with real-world model quirks: reasoning models that
reject temperature=0, thinking models that return no text on a small budget, and provider
errors that must reach the user as a readable sentence.
"""
import asyncio
import socket
import sqlite3
import tempfile
import threading
import unittest
import unittest.mock
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import litellm
from fastapi import HTTPException

from api import handlers
from api.schemas import DataSourceResolveRequest, TitleRequest
from data.engines.models import AgentRunConfig, DataSourceSession
from data.models import DataSource
from dbagent.agents import dbtools
from runtime import runtime as runtime_module
from runtime.runtime import DbAgentRuntime, RegistryLiteLLMConnector
from shared import llm_profile_store
from shared.llm_compat import UserFacingLLMError
from shared.ollama import OLLAMA_TOOL_PROBE


def _reply(content, finish_reason="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=finish_reason)])


class RecordingCompletion:
    """Stands in for litellm.completion (a network call) and records what it was asked."""

    def __init__(self, content="OK"):
        self.content = content
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return _reply(self.content)


def _closed_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ProfileStoreMixin:
    def use_temp_profile_store(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for name, value in (("CONFIG_DIR", root), ("PROFILE_PATH", root / "llm_profiles.json"), ("LOCK_PATH", root / "llm_profiles.lock")):
            patcher = patch.object(llm_profile_store, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def add_profile(self, model="gemini/gemini-4-carbon", provider="gemini", key="test-key"):
        profile = llm_profile_store.create_profile(
            label=model, provider=provider, model=model, api_key=key, api_base="", enabled=True
        )
        llm_profile_store.set_default_profile(profile.id)
        return profile


class ConnectionTestTests(unittest.TestCase):
    def test_thinking_model_with_no_visible_text_still_connects(self):
        fake = RecordingCompletion(content=None)
        with patch("litellm.completion", fake):
            ok, message, detail, _timed_out = handlers._test_profile_connection("gemini", "gemini/gemini-4-carbon", "key", "")
        self.assertTrue(ok)
        self.assertEqual(message, "Connection succeeded")
        self.assertEqual(detail, "")

    def test_budget_leaves_room_for_reasoning(self):
        fake = RecordingCompletion()
        with patch("litellm.completion", fake):
            handlers._test_profile_connection("gemini", "gemini/gemini-4-carbon", "key", "")
        self.assertGreaterEqual(fake.calls[0]["max_tokens"], 256)
        self.assertEqual(fake.calls[0]["reasoning_effort"], "low")

    def test_temperature_locked_model_reaches_the_provider(self):
        # Real LiteLLM, no network mock: before the fix it raised UnsupportedParamsError
        # locally; now the request goes out and fails only because nothing listens there.
        base = f"http://127.0.0.1:{_closed_port()}/v1"
        ok, message, detail, _timed_out = handlers._test_profile_connection("openai", "openai/gpt-6.2-sol", "sk-test", base)
        self.assertFalse(ok)
        self.assertNotIn("UnsupportedParams", detail)
        self.assertEqual(message, f"Could not reach {base}. Check the endpoint URL and your network connection.")

    def test_endpoint_returns_friendly_message_and_raw_detail(self):
        exc = litellm.AuthenticationError("AuthenticationError: OpenAIException - Incorrect API key provided", "openai", "gpt-5.4")

        def failing(**_):
            raise exc

        req = handlers.LlmConfigDraftTestRequest(provider="openai", model="openai/gpt-5.4", api_key="sk-bad")
        with patch("litellm.completion", failing):
            body = asyncio.run(handlers.test_llm_config_draft(req))
        self.assertEqual(body["ok"], False)
        self.assertEqual(body["message"], "OpenAI rejected the API key. Check that it is copied in full and still active.")
        self.assertIn("Incorrect API key provided", body["detail"])

    def test_ollama_test_sends_the_transport_base_not_the_api_suffix(self):
        fake = RecordingCompletion()
        with patch("litellm.completion", fake), patch("shared.ollama.preload_ollama_model"):
            handlers._test_profile_connection("ollama", "ollama_chat/qwen3:8b", "", "http://localhost:11434/api/")
        self.assertEqual(fake.calls[0]["api_base"], "http://localhost:11434")

    def test_other_provider_test_keeps_its_base(self):
        fake = RecordingCompletion()
        with patch("litellm.completion", fake):
            handlers._test_profile_connection("openai", "openai/gpt-5.4", "sk", "http://host/v1/api")
        self.assertEqual(fake.calls[0]["api_base"], "http://host/v1/api")

    def test_local_ollama_test_preloads_then_calls_with_tools(self):
        fake = RecordingCompletion()
        preload = unittest.mock.Mock()
        with patch("litellm.completion", fake), patch("shared.ollama.preload_ollama_model", preload):
            result = handlers._test_profile_connection("ollama", "ollama_chat/qwen3:8b", "", "http://localhost:11434")
        preload.assert_called_once()
        self.assertEqual(preload.call_args.args[:2], ("ollama_chat/qwen3:8b", "http://localhost:11434"))
        call = fake.calls[0]
        self.assertEqual(call["tools"], [OLLAMA_TOOL_PROBE])
        self.assertLessEqual(call["timeout"], 120)
        self.assertGreater(call["timeout"], 100)
        self.assertEqual(call["num_retries"], 0)
        self.assertEqual(call["num_ctx"], 16384)
        self.assertEqual((result[0], result[2], result[3]), (True, "", False))

    def test_cloud_ollama_test_sends_tool_without_preload(self):
        fake = RecordingCompletion()
        preload = unittest.mock.Mock()
        with patch("litellm.completion", fake), patch("shared.ollama.preload_ollama_model", preload):
            ok, _msg, _detail, timed_out = handlers._test_profile_connection(
                "ollama", "ollama_chat/gpt-oss:120b", "key", "https://ollama.com"
            )
        preload.assert_not_called()
        self.assertTrue(ok)
        self.assertFalse(timed_out)
        self.assertEqual(fake.calls[0]["tools"], [OLLAMA_TOOL_PROBE])
        self.assertEqual(fake.calls[0]["timeout"], 45)

    def test_preload_timeout_reports_timed_out(self):
        fake = RecordingCompletion()
        with patch("litellm.completion", fake), patch(
            "shared.ollama.preload_ollama_model", side_effect=TimeoutError("timed out")
        ):
            ok, message, detail, timed_out = handlers._test_profile_connection(
                "ollama", "ollama_chat/qwen3:8b", "", "http://localhost:11434"
            )
        self.assertFalse(ok)
        self.assertTrue(timed_out)
        self.assertIn("did not finish loading", message)
        self.assertIn("timed out", detail)
        self.assertEqual(fake.calls, [])

    def test_preload_connection_failure_is_readable(self):
        with patch("litellm.completion", RecordingCompletion()), patch(
            "shared.ollama.preload_ollama_model", side_effect=ConnectionRefusedError("refused")
        ):
            ok, message, detail, timed_out = handlers._test_profile_connection(
                "ollama", "ollama_chat/qwen3:8b", "", "http://localhost:11434"
            )
        self.assertFalse(ok)
        self.assertFalse(timed_out)
        self.assertEqual(message, "Could not reach Ollama at http://localhost:11434. Start Ollama, then try again.")
        self.assertIn("refused", detail)

    def _http_error_server(self, status, body):
        import http.server, threading

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_model_not_downloaded_says_to_pull_it(self):
        base = self._http_error_server(404, b'{"error":"model \'qwen3:8b\' not found"}')
        fake = RecordingCompletion()
        with patch("litellm.completion", fake):
            ok, message, detail, timed_out = handlers._test_profile_connection("ollama", "ollama_chat/qwen3:8b", "", base)
        self.assertFalse(ok)
        self.assertFalse(timed_out)
        self.assertEqual(message, 'Ollama is running, but qwen3:8b is not downloaded yet. Run "ollama pull qwen3:8b", then try again.')
        self.assertIn("not found", detail)
        self.assertEqual(fake.calls, [])

    def test_load_failure_shows_ollamas_reason(self):
        base = self._http_error_server(500, b'{"error":"model requires more system memory"}')
        with patch("litellm.completion", RecordingCompletion()):
            ok, message, _detail, timed_out = handlers._test_profile_connection("ollama", "ollama_chat/qwen3:8b", "", base)
        self.assertFalse(ok)
        self.assertFalse(timed_out)
        self.assertEqual(message, "Ollama could not load qwen3:8b: model requires more system memory")

    def test_completion_timeout_is_the_time_left_after_preload(self):
        for elapsed, expected in ((30, 90), (115, 10)):
            clock = [1000.0]
            fake = RecordingCompletion()

            def slow_preload(*_a, **_k):
                clock[0] += elapsed

            with patch("litellm.completion", fake), patch(
                "shared.ollama.preload_ollama_model", slow_preload
            ), patch.object(handlers.time, "monotonic", lambda: clock[0]):
                handlers._test_profile_connection("ollama", "ollama_chat/qwen3:8b", "", "http://localhost:11434")
            self.assertEqual(fake.calls[0]["timeout"], expected)

    def test_completion_timeout_reports_timed_out(self):
        def slow(**_):
            raise litellm.Timeout("took too long", "qwen3:8b", "ollama_chat")

        with patch("litellm.completion", slow), patch("shared.ollama.preload_ollama_model"):
            ok, _msg, _detail, timed_out = handlers._test_profile_connection(
                "ollama", "ollama_chat/qwen3:8b", "", "http://localhost:11434"
            )
        self.assertFalse(ok)
        self.assertTrue(timed_out)

    def test_non_ollama_test_unchanged(self):
        fake = RecordingCompletion()
        with patch("litellm.completion", fake):
            result = handlers._test_profile_connection("openai", "openai/gpt-6.2-sol", "key", "")
        self.assertNotIn("tools", fake.calls[0])
        self.assertEqual(fake.calls[0]["timeout"], 45)
        self.assertEqual(fake.calls[0]["num_retries"], 1)
        self.assertIs(result[3], False)


class SideCallTests(ProfileStoreMixin, unittest.TestCase):
    def setUp(self):
        self.use_temp_profile_store()

    def test_empty_reply_does_not_crash(self):
        profile = self.add_profile()
        with patch("litellm.completion", RecordingCompletion(content=None)):
            self.assertEqual(handlers._call_llm_for_selected_model([{"role": "user", "content": "hi"}], profile.id, 0.0, 512), "")

    def test_side_calls_drop_rejected_params_and_think_less(self):
        profile = self.add_profile()
        fake = RecordingCompletion()
        with patch("litellm.completion", fake):
            handlers._call_llm_for_selected_model([{"role": "user", "content": "hi"}], profile.id, 0.0, 512)
        self.assertTrue(fake.calls[0]["drop_params"])
        self.assertEqual(fake.calls[0]["reasoning_effort"], "low")

    def test_no_model_means_the_users_default_profile_not_the_server_env(self):
        self.add_profile(model="gemini/gemini-4-carbon", key="user-key")
        fake = RecordingCompletion()
        with patch("litellm.completion", fake):
            handlers._call_llm_for_selected_model([{"role": "user", "content": "hi"}], None, 0.0, 512)
        self.assertEqual(fake.calls[0]["model"], "gemini/gemini-4-carbon")
        self.assertEqual(fake.calls[0]["api_key"], "user-key")

    def test_title_uses_the_chat_model_with_room_to_think(self):
        self.add_profile(model="gemini/gemini-4-carbon")
        chat_model = self.add_profile(model="openai/glm-5.3", provider="zai")
        llm_profile_store.set_default_profile(llm_profile_store.list_user_profiles()[0].id)
        fake = RecordingCompletion(content="County SAT Leaders")
        with patch("litellm.completion", fake):
            body = asyncio.run(handlers.title(TitleRequest(text="Which county has the most schools?", model=chat_model.id)))
        self.assertEqual(body["title"], "County SAT Leaders")
        self.assertEqual(fake.calls[0]["model"], "openai/glm-5.3")
        self.assertGreaterEqual(fake.calls[0]["max_tokens"], 512)

    def test_data_source_routing_has_room_to_think(self):
        profile = self.add_profile()
        sources = [
            DataSource("a", "Schools", "sqlite", "schools", True),
            DataSource("b", "Debit Card", "sqlite", "debit", True),
        ]
        fake = RecordingCompletion(content='{"source_id": "a", "reason": "schools"}')
        with patch("litellm.completion", fake), patch.object(handlers, "list_data_sources", lambda **_: sources):
            body = asyncio.run(handlers.resolve_data_source_for_query(DataSourceResolveRequest(query="schools?", model=profile.id)))
        self.assertEqual(body["source"]["id"], "a")
        self.assertGreaterEqual(fake.calls[0]["max_tokens"], 1024)


# Recorded from Ollama 0.30.11 qwen3:4b through LiteLLM with reasoning_effort="none" (trimmed).
# Ollama ignores think=false for this model: the reasoning lands in content, ending in </think>.
QWEN3_RESOLVE_REPLY = (
    "Okay, let's see. The user is asking which customers placed the most orders. I need to figure out "
    "which data source to use here.\n\n"
    "The response should be a JSON with source_id and reason.\n\n"
    'So the JSON would be {"source_id": "ds_sales", "reason": "The Sales DB contains orders and customers data."}\n\n'
    "Wait, the reason should be concise. Let me make sure the JSON is compact and only has those two keys.\n"
    "</think>\n\n"
    '{"source_id": "ds_sales", "reason": "The Sales DB contains orders and customers data needed to determine '
    'which customers placed the most orders."}'
)
QWEN3_TITLE_REPLY = (
    "Hmm, the user wants me to create a very short title that summarizes a database question in 3 to 6 words. "
    "They specified it should be in Title Case with no quotes or punctuation.\n\n"
    "I think this is the best fit. No need to overcomplicate it.\n"
    "</think>\n\nCustomer Orders Last Month Count"
)
QWEN3_TITLE_TRUNCATED = (
    "We are to write a very short title (3 to 6 words) in Title Case, no punctuation, no quotes.\n"
    ' The question: "How many orders did each customer place last month?"\n\n'
    '   Option 1: "Customer Orders Last Month Count" -> 4 words'
)


class ExtractJsonObjectTests(unittest.TestCase):
    def test_clean_and_fenced_json_parse_as_before(self):
        self.assertEqual(handlers._extract_json_object('{"source_id": "a", "reason": "x"}'), {"source_id": "a", "reason": "x"})
        self.assertEqual(handlers._extract_json_object('```json\n{"source_id": "a"}\n```'), {"source_id": "a"})
        self.assertEqual(handlers._extract_json_object('Here: {"a": {"b": [1, 2]}} done'), {"a": {"b": [1, 2]}})
        self.assertEqual(handlers._extract_json_object("[1, 2]"), {})

    def test_text_without_json_still_raises(self):
        with self.assertRaises(ValueError):
            handlers._extract_json_object("I could not decide.")

    def test_reasoning_with_a_draft_object_and_the_answer(self):
        self.assertEqual(handlers._extract_json_object(QWEN3_RESOLVE_REPLY)["source_id"], "ds_sales")

    def test_braces_that_are_not_json_are_skipped(self):
        text = 'Keys are {source_id, reason}. {"source_id": "b", "reason": "debit"} and {not json}'
        self.assertEqual(handlers._extract_json_object(text), {"source_id": "b", "reason": "debit"})

    def test_two_objects_in_a_row_take_the_first(self):
        text = '{"source_id": "a", "reason": "x"}\n{"source_id": "b", "reason": "y"}'
        self.assertEqual(handlers._extract_json_object(text), {"source_id": "a", "reason": "x"})


class ReasoningLeakSideCallTests(ProfileStoreMixin, unittest.TestCase):
    def setUp(self):
        self.use_temp_profile_store()

    def _ollama_profile(self):
        profile = llm_profile_store.create_profile(
            label="qwen3:4b", provider="ollama", model="ollama_chat/qwen3:4b", api_key="",
            api_base="http://localhost:11434", enabled=True,
        )
        llm_profile_store.set_default_profile(profile.id)
        return profile

    def _side_call(self, content, profile):
        with patch("litellm.completion", RecordingCompletion(content=content)):
            return handlers._call_llm_for_selected_model([{"role": "user", "content": "hi"}], profile.id, 0.0, 512)

    def test_a_lone_closing_think_tag_from_a_hosted_model_is_kept(self):
        reply = "To end the block, write </think> and then the answer"
        self.assertEqual(self._side_call(reply, self.add_profile()), reply)

    def test_a_lone_closing_think_tag_from_local_ollama_is_stripped(self):
        reply = "To end the block, write </think> and then the answer"
        self.assertEqual(self._side_call(reply, self._ollama_profile()), "and then the answer")

    def test_qwen3_title_reasoning_from_a_hosted_model_is_not_cut(self):
        # Same text from a non-Ollama provider: no orphan strip, and the long first line is not a title.
        self.assertEqual(self._title(QWEN3_TITLE_REPLY, self.add_profile()), "")

    def _title(self, content, profile):
        with patch("litellm.completion", RecordingCompletion(content=content)):
            return asyncio.run(handlers.title(TitleRequest(text="How many orders did each customer place last month?", model=profile.id)))["title"]

    def test_title_from_qwen3_reasoning_is_the_answer(self):
        self.assertEqual(self._title(QWEN3_TITLE_REPLY, self._ollama_profile()), "Customer Orders Last Month Count")

    def test_title_from_truncated_reasoning_is_empty_so_the_sidebar_keeps_the_query(self):
        self.assertEqual(self._title(QWEN3_TITLE_TRUNCATED, self._ollama_profile()), "")

    def test_clean_short_titles_are_unchanged(self):
        profile = self.add_profile()
        for reply, expected in (
            ("County SAT Leaders", "County SAT Leaders"),
            ('"Top Debit Card Spenders"\n', "Top Debit Card Spenders"),
            ("\nSchool Enrollment By County\nExtra line", "School Enrollment By County"),
        ):
            self.assertEqual(self._title(reply, profile), expected, reply)

    def test_resolve_reads_the_answer_after_qwen3_reasoning(self):
        profile = self._ollama_profile()
        sources = [
            DataSource("ds_hr", "hr", "mysql", "HR", True, database="hr", description="employees, payroll"),
            DataSource("ds_sales", "sales", "postgres", "Sales DB", True, database="sales", description="orders, customers, invoices"),
        ]
        with (
            patch("litellm.completion", RecordingCompletion(content=QWEN3_RESOLVE_REPLY)),
            patch.object(handlers, "list_data_sources", lambda **_: sources),
            self.assertNoLogs(handlers.logger, level="WARNING"),
        ):
            body = asyncio.run(handlers.resolve_data_source_for_query(
                DataSourceResolveRequest(query="Which customers placed the most orders?", model=profile.id)
            ))
        self.assertEqual(body["source"]["id"], "ds_sales")
        self.assertTrue(body["reason"].startswith("The Sales DB contains orders"), body["reason"])


class ResolveTimeoutTests(unittest.TestCase):
    def test_resolve_timeout_local_ollama_vs_others(self):
        specs = {
            "local": SimpleNamespace(litellm_model="ollama_chat/qwen3:8b", api_base="http://localhost:11434"),
            "cloud": SimpleNamespace(litellm_model="ollama_chat/gpt-oss:120b", api_base="https://ollama.com"),
            "openai": SimpleNamespace(litellm_model="openai/gpt-5.4", api_base=""),
        }
        with patch.object(handlers, "get_spec", lambda model_id: specs[model_id]):
            self.assertEqual(handlers._resolve_timeout_seconds("local"), 120.0)
            self.assertEqual(handlers._resolve_timeout_seconds("cloud"), 20.0)
            self.assertEqual(handlers._resolve_timeout_seconds("openai"), 20.0)

    def test_resolve_timeout_without_a_spec_stays_short(self):
        def no_models(_):
            raise ValueError("no models configured")

        with patch.object(handlers, "get_spec", no_models):
            self.assertEqual(handlers._resolve_timeout_seconds(None), 20.0)
            self.assertEqual(handlers._resolve_timeout_seconds("missing"), 20.0)

    def test_resolve_handler_passes_the_timeout_to_wait_for(self):
        sources = [
            DataSource("a", "Schools", "sqlite", "schools", True),
            DataSource("b", "Debit Card", "sqlite", "debit", True),
        ]
        seen = {}
        real_wait_for = asyncio.wait_for

        async def spy(awaitable, timeout):
            seen["timeout"] = timeout
            return await real_wait_for(awaitable, timeout)

        with (
            patch.object(handlers, "list_data_sources", lambda **_: sources),
            patch.object(handlers, "_resolve_timeout_seconds", lambda _: 120.0),
            patch.object(handlers, "_call_llm_for_selected_model", lambda *a, **k: '{"source_id": "a", "reason": "x"}'),
            patch.object(handlers.asyncio, "wait_for", spy),
        ):
            body = asyncio.run(handlers.resolve_data_source_for_query(DataSourceResolveRequest(query="schools?", model="m")))
        self.assertEqual(body["source"]["id"], "a")
        self.assertEqual(seen["timeout"], 120.0)

    def test_a_model_too_slow_to_choose_leaves_it_to_the_words_of_the_question(self):
        sources = [
            DataSource("a", "bird", "sqlite", "Schools", True, database="california_schools"),
            DataSource("b", "bird", "sqlite", "Superhero", True, database="superhero"),
        ]
        gate = threading.Event()
        self.addCleanup(gate.set)

        async def ask(query):
            try:
                return await handlers.resolve_data_source_for_query(DataSourceResolveRequest(query=query, model="m"))
            finally:
                gate.set()

        with (
            patch.object(handlers, "list_data_sources", lambda **_: sources),
            patch.object(handlers, "_resolve_timeout_seconds", lambda _: 0.05),
            patch.object(handlers, "_call_llm_for_selected_model", lambda *a, **k: gate.wait(5) and "{}"),
        ):
            self.assertEqual(asyncio.run(ask("How many heroes does each publisher have?"))["source"]["id"], "b")
            gate.clear()
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(ask("What is the weather?"))
        self.assertEqual(caught.exception.status_code, 408)


class AgentConnectorTests(ProfileStoreMixin, unittest.TestCase):
    def setUp(self):
        self.use_temp_profile_store()

    def test_agent_calls_drop_rejected_params(self):
        profile = self.add_profile(model="openai/gpt-6.2-sol", provider="openai")
        connector = RegistryLiteLLMConnector(profile.id)
        seen = []

        def fake(**kwargs):
            seen.append(kwargs)
            return litellm.completion(model="openai/gpt-5.4", messages=kwargs["messages"], mock_response="SELECT 1")

        connector._litellm = SimpleNamespace(completion=fake)
        connector.complete([{"role": "user", "content": "hi"}], [])
        self.assertTrue(seen[0]["drop_params"])
        self.assertNotIn("reasoning_effort", seen[0])

    def test_provider_errors_become_user_facing(self):
        profile = self.add_profile(model="gemini/gemini-4-carbon")
        connector = RegistryLiteLLMConnector(profile.id)

        def failing(**_):
            raise litellm.RateLimitError("RateLimitError: quota exceeded", "gemini", "gemini-4-carbon")

        connector._litellm = SimpleNamespace(completion=failing)
        with self.assertRaises(UserFacingLLMError) as caught:
            connector.complete([{"role": "user", "content": "hi"}], [])
        self.assertEqual(
            caught.exception.user_message,
            "Gemini rate limit or quota reached. Wait a minute and try again, or check your plan's usage limits.",
        )


class RaisingConnector:
    model_name = "test"

    def __init__(self, _, **_kwargs):
        pass

    def complete(self, messages, tools):
        raise UserFacingLLMError("Gemini rejected the API key. Check that it is copied in full and still active.")


class RuntimeErrorDisplayTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_shows_the_friendly_message(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        runtime = DbAgentRuntime()
        runtime._ipc_dir_for_task = lambda task: root
        runtime._log_dir_for_task = lambda task: root
        path = root / "a.sqlite"
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE t (id INTEGER)")
        source = DataSource("a", "test", "sqlite", "a", True, db_path=path)
        session = DataSourceSession("a", source, AgentRunConfig(dbtools.DBType.SQLITE, str(path), ""), root)
        await runtime.init_session(task_id="a", data_session=session, user_query="hi", model=None)
        with patch.object(runtime_module, "RegistryLiteLLMConnector", RaisingConnector):
            result = await asyncio.wait_for(runtime.run_turn(task_id="a", message="hi"), 5)
        friendly = "Gemini rejected the API key. Check that it is copied in full and still active."
        self.assertEqual(result["state"]["error"], friendly)
        self.assertIn({"type": "error", "message": friendly}, result["state"]["agent_events"])


if __name__ == "__main__":
    unittest.main()
