import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from dbagent.agents import interaction_tools, sql_agent
from dbagent.agents.interaction_tools import (
    WRITE_IPC_TIMEOUT_SECS,
    build_interaction_handlers,
    build_interaction_tool_schemas,
)


class _Stop(Exception):
    pass


def _names(schemas):
    return [t["function"]["name"] for t in schemas]


def _respond_once(ipc_dir, response, seen):
    """Wait for a req file, record its payload, write the matching resp."""
    def run():
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            for req in Path(ipc_dir).glob("req_*.json"):
                seen.append(json.loads(req.read_text(encoding="utf-8")))
                token = req.stem[len("req_"):]
                (Path(ipc_dir) / f"resp_{token}.json").write_text(
                    json.dumps(response), encoding="utf-8"
                )
                return
            time.sleep(0.02)
    t = threading.Thread(target=run)
    t.start()
    return t


class WriteToolSchemaTests(unittest.TestCase):
    def test_default_has_no_write_tools_and_nothing_can_confirm(self):
        for kwargs in ({}, {"include_writes": True}):
            names = _names(build_interaction_tool_schemas(**kwargs))
            for name in names:
                self.assertNotIn("confirm", name)
                self.assertNotIn("approve", name)
        self.assertNotIn("write_data", _names(build_interaction_tool_schemas()))
        self.assertNotIn("revert_data", _names(build_interaction_tool_schemas()))

    def test_write_tools_schema(self):
        schemas = {t["function"]["name"]: t["function"]
                   for t in build_interaction_tool_schemas(include_writes=True)}
        self.assertEqual(schemas["write_data"]["parameters"]["required"], ["sql"])
        self.assertEqual(schemas["revert_data"]["parameters"]["required"], ["write_id"])
        self.assertIn("Never put writes in the final SQL", schemas["write_data"]["description"])

    def test_handlers_only_with_include_writes(self):
        self.assertNotIn("write_data", build_interaction_handlers(None, None, "x"))
        h = build_interaction_handlers(None, None, "x", include_writes=True)
        self.assertIn("write_data", h)
        self.assertIn("revert_data", h)


class SQLAgentWriteToolsTests(unittest.TestCase):
    def _tools_for(self, **kwargs):
        agent = sql_agent.SQLAgent(connector=mock.Mock(), config=mock.Mock())
        captured = {}

        def fake_build(db_type, extra_tools):
            captured["tools"] = extra_tools
            raise _Stop

        with mock.patch.object(sql_agent, "build_llm_tools", fake_build):
            with self.assertRaises(_Stop):
                agent.run(prompt="p", db_type=mock.Mock(), db_path=None, **kwargs)
        return _names(captured["tools"] or [])

    def test_default_run_has_no_write_tools(self):
        with tempfile.TemporaryDirectory() as d:
            names = self._tools_for(ipc_dir=d)
        self.assertIn("ask", names)
        self.assertNotIn("write_data", names)

    def test_enable_writes_needs_ipc_dir(self):
        self.assertEqual(self._tools_for(enable_writes=True, ask_callback=lambda q: ""), ["ask"])

    def test_enable_writes_with_ipc_dir_adds_tools(self):
        with tempfile.TemporaryDirectory() as d:
            names = self._tools_for(ipc_dir=d, enable_writes=True)
        self.assertIn("write_data", names)
        self.assertIn("revert_data", names)


class WriteToolIpcTests(unittest.TestCase):
    def test_write_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            seen = []
            t = _respond_once(d, {"message": "Applied as W1."}, seen)
            h = build_interaction_handlers(None, None, d, include_writes=True)
            out = h["write_data"](sql="DELETE FROM t WHERE id=1")
            t.join()
        self.assertEqual(out, "Applied as W1.")
        self.assertEqual(seen, [{"kind": "write", "sql": "DELETE FROM t WHERE id=1"}])

    def test_revert_round_trip_and_error_response(self):
        with tempfile.TemporaryDirectory() as d:
            seen = []
            t = _respond_once(d, {"error": "unsupported kind"}, seen)
            h = build_interaction_handlers(None, None, d, include_writes=True)
            out = h["revert_data"](write_id="W3")
            t.join()
        self.assertEqual(out, "unsupported kind")
        self.assertEqual(seen, [{"kind": "revert", "write_id": "W3"}])

    def test_timeout_returns_expired_message_and_cleans_up(self):
        self.assertEqual(WRITE_IPC_TIMEOUT_SECS, 630)
        with tempfile.TemporaryDirectory() as d:
            h = build_interaction_handlers(None, None, d, include_writes=True)
            with mock.patch.object(interaction_tools, "WRITE_IPC_TIMEOUT_SECS", 0.3):
                out = h["write_data"](sql="DELETE FROM t")
            self.assertIn("expired", out)
            self.assertEqual(list(Path(d).glob("req_*.json")), [])

    def test_ask_still_uses_180s_timeout(self):
        self.assertEqual(interaction_tools.ASK_IPC_TIMEOUT_SECS, 180.0)


if __name__ == "__main__":
    unittest.main()
