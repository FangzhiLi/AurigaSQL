"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests.

Stop must end a turn at once, even while the model call is in flight, so the user can send
the next message straight away.
"""
import asyncio
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import litellm

from data.engines.models import AgentRunConfig, DataSourceSession
from data.models import DataSource
from dbagent.agents.dbtools import DBType
from dbagent.connectors.base import LLMResponse
from runtime import runtime as runtime_module
from runtime.runtime import STOPPED_TEXT, DbAgentRuntime
from shared.model_registry import ModelSpec

ANSWER = "```sql\nSELECT COUNT(*) AS n FROM drivers\n```"
SPEC = ModelSpec(id="fixture", label="Fixture", provider="openai", litellm_model="openai/fixture-model", api_key="test-key")


class StopTurnTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        db_path = root / "drivers.sqlite"
        with closing(sqlite3.connect(db_path)) as connection, connection:
            connection.execute("CREATE TABLE drivers (id INTEGER)")
            connection.execute("INSERT INTO drivers VALUES (1), (2)")
        connection.close()
        source = DataSource("fixture", "test", "sqlite", "fixture", True, db_path=db_path)
        session = DataSourceSession("task", source, AgentRunConfig(DBType.SQLITE, str(db_path), ""), root)
        self.runtime = DbAgentRuntime()
        self.runtime._ipc_dir_for_task = lambda _: root
        self.runtime._log_dir_for_task = lambda _: root
        await self.runtime.init_session(task_id="task", data_session=session, user_query="count", model=None)

    async def test_stop_aborts_the_model_call_and_the_next_message_runs_at_once(self):
        real_acompletion = litellm.acompletion
        started = asyncio.Event()
        aborted = asyncio.Event()
        replies = []

        async def acompletion(**kwargs):
            if not replies:
                replies.append("hang")
                started.set()
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    aborted.set()
                    raise
            return await real_acompletion(model="openai/gpt-5.4", messages=kwargs["messages"], mock_response=ANSWER)

        def completion(**_):
            # A blocking call the user's Stop cannot interrupt: the agent must not use it.
            time.sleep(5)
            raise AssertionError("the agent waited for a blocking model call")

        with (
            patch.object(runtime_module, "get_spec", lambda _: SPEC),
            patch("litellm.acompletion", acompletion),
            patch("litellm.completion", completion),
        ):
            first = asyncio.create_task(self.runtime.run_turn(task_id="task", message="count"))
            await asyncio.wait_for(started.wait(), 5)
            t0 = time.monotonic()
            self.runtime.request_cancel("task")
            second = await asyncio.wait_for(self.runtime.run_turn(task_id="task", message="count again"), 5)
            elapsed = time.monotonic() - t0
            stopped = await first

        self.assertTrue(aborted.is_set(), "the model request was left running")
        self.assertLess(elapsed, 2)
        self.assertEqual(stopped["response"], "Cancelled.")
        self.assertIn(ANSWER, second["response"])
        trajectory = second["state"]["tool_trajectory"]
        # The stopped turn stays in the conversation, closed the same way as a stop after tool calls.
        stop_at = trajectory.index({"role": "assistant", "content": STOPPED_TEXT})
        self.assertIn("count", trajectory[stop_at - 1]["content"])
        self.assertIn("count again", trajectory[stop_at + 1]["content"])

    async def test_next_message_waits_for_a_stopped_turn_still_finishing_a_step(self):
        release = threading.Event()
        in_step = threading.Event()

        class SlowStepConnector:
            model_name = "fixture"
            calls = 0

            def __init__(self, *_args, **_kwargs):
                pass

            def complete(self, messages, tools):
                SlowStepConnector.calls += 1
                if SlowStepConnector.calls == 1:
                    # Stands in for a step Stop cannot cut short, such as a long query.
                    in_step.set()
                    release.wait(5)
                return LLMResponse(ANSWER, "stop", {"role": "assistant", "content": ANSWER})

        with patch.object(runtime_module, "RegistryLiteLLMConnector", SlowStepConnector):
            first = asyncio.create_task(self.runtime.run_turn(task_id="task", message="count"))
            await asyncio.to_thread(in_step.wait, 5)
            self.runtime.request_cancel("task")
            second = asyncio.create_task(self.runtime.run_turn(task_id="task", message="count again"))
            await asyncio.sleep(0.2)
            self.assertFalse(second.done())
            release.set()
            result = await asyncio.wait_for(second, 5)
            await first

        self.assertIn(ANSWER, result["response"])

    async def test_next_message_is_refused_when_the_stopped_turn_does_not_finish(self):
        release = threading.Event()
        in_step = threading.Event()

        class StuckConnector:
            model_name = "fixture"

            def __init__(self, *_args, **_kwargs):
                pass

            def complete(self, messages, tools):
                in_step.set()
                release.wait(5)
                return LLMResponse(ANSWER, "stop", {"role": "assistant", "content": ANSWER})

        with (
            patch.object(runtime_module, "RegistryLiteLLMConnector", StuckConnector),
            patch.object(runtime_module, "STOPPING_TURN_WAIT_SECS", 0.1),
        ):
            first = asyncio.create_task(self.runtime.run_turn(task_id="task", message="count"))
            await asyncio.to_thread(in_step.wait, 5)
            self.runtime.request_cancel("task")
            with self.assertRaisesRegex(ValueError, "already running"):
                await self.runtime.run_turn(task_id="task", message="count again")
            release.set()
            await first


if __name__ == "__main__":
    unittest.main()
