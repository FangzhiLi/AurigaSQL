"""Keeps the bundled local model on track.

A 2B model usually finds the right query, but it also reads whole tables into its context, runs the
same query again and again, and forgets to finish with the SQL. Hosted models don't need any of this,
so only the bundled model goes through here.
"""

from __future__ import annotations

import json
import re
from typing import Any

from runtime.sql_text import is_sql

MAX_OUTPUT_TOKENS = 2048
# At temperature 0 it repeats itself more: 11 of 36 demo answers were right, against 17 of 36 with these.
SAMPLING = {"temperature": 0.6, "top_p": 0.95, "presence_penalty": 0.5}
TOOL_RESULT_CHARS = 4_000
# About 20,000 tokens of table data, which leaves room in a 32,768-token context for the reply.
ALL_TOOL_RESULTS_CHARS = 44_000
MAX_CALLS_PER_TURN = 14
SAME_CALL_LIMIT = 3
QUESTION_LABEL = "User question:\n"

CUT_NOTE = "\n[Result cut off here. Use LIMIT, WHERE or an aggregate to get less.]"
DROPPED_NOTE = "[Earlier result removed to save space.]"
REPEAT_NOTE = "\n[You already ran this. Try something different, or give the final SQL now.]"
GAVE_UP = (
    "I couldn't find an answer to this. Try asking in a different way, "
    "or choose a larger model in Settings."
)

_FENCED_SQL = re.compile(r"```[ \t]*\w*[ \t]*\r?\n?\s*((?:select|with|explain)\b.*?)```", re.IGNORECASE | re.DOTALL)
# A look at the data on the way to an answer, not an answer.
_LOOKING = re.compile(r"^\s*(?:select\s+\*|pragma\b|explain\b)", re.IGNORECASE)
_CHANGES_DATA = {"write_data", "revert_data"}
# "How many heroes does each publisher have?" once made it suggest adding a hero.
_ASKS_FOR_A_CHANGE = re.compile(
    r"\b(?:add|insert|create|put|save|set|change|update|edit|fix|correct|rename|replace|increase|decrease|raise|reduce|move|"
    r"delete|remove|drop|erase|undo|revert|restore)\b"
    r"|添加|增加|加上|加一|新增|插入|写入|新建|创建|修改|改成|改为|更改|更新|更换|替换|删除|删掉|去掉|移除|清空|撤销|撤回|恢复|还原",
    re.IGNORECASE,
)

Message = dict[str, Any]


def fit_messages(messages: list[Message]) -> list[Message]:
    """The same conversation with long tool results cut, the oldest ones dropped if there are too many,
    and a note on results the model has asked for before."""
    fitted: list[Message] = []
    seen: set[tuple[str, str]] = set()
    repeats: set[str] = set()
    for message in messages:
        content = message.get("content")
        if message.get("role") == "user":
            seen.clear()
        for call_id, name, arguments in _calls(message):
            if (name, arguments) in seen:
                repeats.add(call_id)
            seen.add((name, arguments))
        if message.get("role") == "tool" and isinstance(content, str) and len(content) > TOOL_RESULT_CHARS:
            message = {**message, "content": content[:TOOL_RESULT_CHARS] + CUT_NOTE}
        if message.get("role") == "tool" and message.get("tool_call_id") in repeats:
            message = {**message, "content": str(message.get("content") or "") + REPEAT_NOTE}
        fitted.append(message)
    results = [i for i, message in enumerate(fitted) if message.get("role") == "tool"]
    total = sum(len(str(fitted[i].get("content") or "")) for i in results)
    for i in results[:-1]:
        if total <= ALL_TOOL_RESULTS_CHARS:
            break
        total -= len(str(fitted[i].get("content") or "")) - len(DROPPED_NOTE)
        fitted[i] = {**fitted[i], "content": DROPPED_NOTE}
    return fitted


def tools_for(messages: list[Message], tools: list[Message]) -> list[Message]:
    """Without those that change data, unless this conversation asked for a change."""
    if _asked_for_a_change(messages):
        return tools
    return [tool for tool in tools if (tool.get("function") or {}).get("name") not in _CHANGES_DATA]


def _asked_for_a_change(messages: list[Message]) -> bool:
    # The app's own instructions come before the question, in the same message.
    questions = (str(m.get("content") or "").rpartition(QUESTION_LABEL)[2] for m in messages if m.get("role") == "user")
    return any(_ASKS_FOR_A_CHANGE.search(question) for question in questions)


def _calls(message: Message) -> list[tuple[str, str, str]]:
    return [
        (call.get("id") or "", (call.get("function") or {}).get("name") or "", (call.get("function") or {}).get("arguments") or "")
        for call in message.get("tool_calls") or []
    ]


def _last_good_sql(turn: list[Message]) -> str:
    """The last query of this turn that ran, returned rows and was more than a look at a table."""
    results = {message.get("tool_call_id"): str(message.get("content") or "") for message in turn if message.get("role") == "tool"}
    found: list[str] = []
    for message in turn:
        for call_id, name, arguments in _calls(message):
            result = results.get(call_id, "").strip()
            if not (name.startswith("run_") and name.endswith("_readonly")) or not result or result.startswith("Error") or result == "[]":
                continue
            try:
                sql = json.loads(arguments).get("sql")
            except (ValueError, AttributeError):
                continue
            if isinstance(sql, str) and sql.strip():
                found.append(sql.strip().rstrip(";"))
    return next((sql for sql in reversed(found) if not _LOOKING.match(sql)), "")


def closing_text(messages: list[Message], reply: Message, cut_off: bool = False) -> str | None:
    """What to end the turn with instead of the model's reply, or None to use the reply as it is.
    A reply that was cut off is one where it wrote in circles until it ran out of room."""
    start = max((i for i, message in enumerate(messages) if message.get("role") == "user"), default=-1) + 1
    turn = messages[start:]
    earlier = [(name, arguments) for message in turn for _, name, arguments in _calls(message)]
    content = str(reply.get("content") or "").strip()
    calls = _calls(reply)
    if calls:
        rounds = sum(1 for message in turn if message.get("tool_calls"))
        repeated = all(earlier.count((name, arguments)) >= SAME_CALL_LIMIT for _, name, arguments in calls)
        unasked = any(name in _CHANGES_DATA for _, name, _ in calls) and not _asked_for_a_change(messages)
        if rounds < MAX_CALLS_PER_TURN and not repeated and not unasked and not cut_off:
            return None
    elif (fenced := _FENCED_SQL.search(content)) and is_sql(fenced.group(1)):
        return None
    if any(name in _CHANGES_DATA for name, _ in earlier):
        return None if content or not calls else GAVE_UP
    sql = _last_good_sql(turn)
    if sql:
        return f"```sql\n{sql}\n```"
    return None if content and not calls and not cut_off else GAVE_UP
