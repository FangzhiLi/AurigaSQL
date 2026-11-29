"""Progress must reach subscribers while the agent is still running, without log files."""
import asyncio
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from data.models import DataSource
from data.engines.models import AgentRunConfig, DataSourceSession
from dbagent.agents.dbtools import DBType
from dbagent.connectors.base import LLMResponse
from runtime.runtime import DbAgentRuntime


class RuntimeProgressTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_progress_with_logging_off_on_and_temporary(self):
        for temporary, logging in [(False, False), (False, True), (True, True)]:
            with self.subTest(temporary=temporary, logging=logging):
                await self.check_progress(temporary=temporary, logging=logging)

    async def check_progress(self, *, temporary, logging):
        gate = threading.Event()
        first_response = threading.Event()

        class ControlledConnector:
            model_name = "fixture"

            def __init__(self, *args, **kwargs):
                self.calls = 0

            def complete(self, messages, tools):
                self.calls += 1
                if self.calls == 1 and not first_response.wait(5):
                    raise TimeoutError("test did not release the first model response")
                sql = "SELECT COUNT(*) AS n FROM drivers"
                if self.calls == 4:
                    text = f"```sql\n{sql}\n```"
                    return LLMResponse(text, "stop", {"role": "assistant", "content": text})
                if self.calls == 2 and not gate.wait(5):
                    raise TimeoutError("test did not release the model")
                name = ["list_sqlite_tables", "run_sqlite_readonly", "validate_sqlite_query"][self.calls - 1]
                args = {"db_path": str(db_path)} if self.calls == 1 else (
                    {"db_path": str(db_path), "sql": sql} if self.calls == 2 else {"sql": sql})
                call = {"id": f"call-{len(messages)}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
                return LLMResponse("", "tool_calls", {"role": "assistant", "tool_calls": [call]}, [call])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db_path = root / "drivers.sqlite"
            with sqlite3.connect(db_path) as connection:
                connection.execute("CREATE TABLE drivers (id INTEGER)")
                connection.execute("INSERT INTO drivers VALUES (1), (2)")
            source = DataSource("fixture", "test", "sqlite", "fixture", True, db_path=db_path)
            workspace = root / "workspace"
            workspace.mkdir()
            session = DataSourceSession("task", source, AgentRunConfig(DBType.SQLITE, str(db_path), ""), workspace)
            runtime = DbAgentRuntime()

            def mkdir(name):
                path = root / name
                path.mkdir(exist_ok=True)
                return path

            runtime._ipc_dir_for_task = lambda _: mkdir("ipc")
            runtime._log_dir_for_task = lambda _: mkdir("logs")
            await runtime.init_session(task_id="task", data_session=session, user_query="count", model=None, temporary=temporary)
            queue = await runtime.event_bus.subscribe("task")
            try:
                with patch("runtime.runtime.RegistryLiteLLMConnector", ControlledConnector), patch.dict(
                    os.environ, {"AURIGASQL_ENABLE_LLM_LOGGER": str(logging).lower()},
                ):
                    for message in ["count", "count again"]:
                        gate.clear()
                        first_response.clear()
                        turn = asyncio.create_task(runtime.run_turn(task_id="task", message=message))
                        received = []
                        try:
                            while True:
                                event = await asyncio.wait_for(queue.get(), 3)
                                received.append(event)
                                if event.payload.get("phase") == "waiting_for_model":
                                    break
                            self.assertFalse(turn.done())
                            self.assertFalse(any(event.payload["type"] == "tool_call" for event in received))
                            inspection = [event.payload for event in received if event.payload["type"] == "schema_inspection"]
                            self.assertEqual([event["status"] for event in inspection], ["started", "completed"])
                            self.assertIn("CREATE TABLE drivers", inspection[-1]["schema"])
                            first_response.set()
                            while True:
                                event = await asyncio.wait_for(queue.get(), 3)
                                received.append(event)
                                if event.payload["type"] == "tool_result":
                                    break
                            self.assertFalse(turn.done(), "schema progress must arrive before model completion")
                            self.assertEqual(received[-1].payload["name"], "list_sqlite_tables")
                            self.assertFalse(any(event.payload["type"] == "final_answer" for event in received))
                            if temporary or not logging:
                                self.assertFalse((root / "logs").exists(), "progress must not require writing a trajectory")
                        finally:
                            first_response.set()
                            gate.set()
                            result = await asyncio.wait_for(turn, 3)
                        while not queue.empty():
                            received.append(queue.get_nowait())
                        payloads = [event.payload for event in received]
                        self.assertEqual([event["text"] for event in payloads if event["type"] == "user_message"], [message])
                        for event_type in ["tool_call", "tool_result"]:
                            self.assertEqual([event["name"] for event in payloads if event["type"] == event_type],
                                             ["list_sqlite_tables", "run_sqlite_readonly", "validate_sqlite_query"])
                        self.assertFalse(any(str(event.get("result", "")).startswith("Error") for event in payloads))
                        self.assertEqual(sum(event["type"] == "final_answer" for event in payloads), 1)
                        self.assertEqual(sum(event["type"] == "done" for event in payloads), 1)
                        self.assertIn({"type": "runtime_status", "status": "running", "phase": "preparing_result"}, payloads)
                        self.assertEqual([event.index for event in received], list(range(received[0].index, received[-1].index + 1)))
                        self.assertTrue(result["state"]["task_done"])
                        self.assertIn("2", result["state"]["_freechat_result"])
            finally:
                first_response.set()
                gate.set()
                runtime.event_bus.unsubscribe("task", queue)
                runtime.cleanup("task")
