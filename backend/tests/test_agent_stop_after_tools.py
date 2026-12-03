"""Run with PYTHONPATH=backend:src python -m unittest discover -s backend/tests -p test_agent_stop_after_tools.py."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from dbagent.agents.dbtools import DBType
from dbagent.agents.sql_agent import SQLAgent
from dbagent.config import AgentConfig
from dbagent.connectors.base import LLMResponse


def _tool_call():
    call = {"id": "call-1", "type": "function", "function": {"name": "no_such_tool", "arguments": json.dumps({})}}
    return LLMResponse("", "tool_calls", {"role": "assistant", "tool_calls": [call]}, [call])


def _final(text):
    return LLMResponse(text, "stop", {"role": "assistant", "content": text})


class _Connector:
    model_name = "test"

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = 0

    def complete(self, messages, tools):
        self.calls += 1
        return self.steps.pop(0)


class StopAfterToolsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "t.db")
        sqlite3.connect(self.db).close()

    def _run(self, connector, stop_after_tools):
        items = []
        output = SQLAgent(connector, AgentConfig(max_steps=5)).run(
            prompt="p", db_type=DBType.SQLITE, db_path=self.db,
            on_trajectory_item=items.append, stop_after_tools=stop_after_tools,
        )
        return output, items

    def test_closing_text_ends_the_run_without_another_model_call(self):
        connector = _Connector(_tool_call(), _final("never asked"))
        output, items = self._run(connector, lambda: "Closing words.")
        self.assertEqual(connector.calls, 1)
        self.assertEqual(output.final_text, "Closing words.")
        self.assertEqual(output.final_sql, "")
        self.assertEqual(output.llm_call_count, 1)
        self.assertEqual(output.trajectory[-1], {"role": "assistant", "content": "Closing words."})
        self.assertEqual(items[-1], {"role": "assistant", "content": "Closing words."})
        self.assertEqual(output.trajectory[-2]["role"], "tool")

    def test_no_closing_text_keeps_the_loop_going(self):
        connector = _Connector(_tool_call(), _final("Done."))
        output, _ = self._run(connector, lambda: None)
        self.assertEqual(connector.calls, 2)
        self.assertEqual(output.final_text, "Done.")


if __name__ == "__main__":
    unittest.main()
