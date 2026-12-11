import json
import unittest

from runtime.runtime import extract_executable_sql
from runtime.small_model import ALL_TOOL_RESULTS_CHARS, CUT_NOTE, DROPPED_NOTE, GAVE_UP, MAX_CALLS_PER_TURN, REPEAT_NOTE, TOOL_RESULT_CHARS, closing_text, fit_messages, tools_for


def call(call_id, sql, name="run_sqlite_readonly"):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps({"sql": sql})}}
    ]}


def result(call_id, content='[["x"]]'):
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def ran(call_id, sql, content='[["x"]]'):
    return [call(call_id, sql), result(call_id, content)]


ASK = [{"role": "system", "content": "s"}, {"role": "user", "content": "How many?"}]
SAY = {"role": "assistant", "content": "There are 3."}


class ClosingTextTests(unittest.TestCase):
    def test_a_reply_with_sql_or_a_new_call_is_left_alone(self):
        fenced = {"role": "assistant", "content": "```sql\nSELECT 2\n```"}
        self.assertIsNone(closing_text(ASK + ran("1", "SELECT 1"), fenced))
        self.assertIsNone(closing_text(ASK + ran("1", "SELECT 1"), call("2", "SELECT 2")))

    def test_small_talk_is_left_alone(self):
        self.assertIsNone(closing_text(ASK, SAY))

    def test_a_forgotten_query_is_the_last_one_that_worked(self):
        turn = ran("1", "SELECT COUNT(*) FROM a;") + ran("2", "SELECT * FROM a") + ran("3", "SELECT b", "Error executing SQL: no") + ran("4", "SELECT c", "[]")
        self.assertEqual(closing_text(ASK + turn, SAY), "```sql\nSELECT COUNT(*) FROM a\n```")

    def test_a_sentence_in_a_code_block_is_not_a_query(self):
        prose = {"role": "assistant", "content": "```sql\nSELECT query result, not a write operation. Since no data was changed, done.\n```"}
        self.assertIn("COUNT(*)", closing_text(ASK + ran("1", "SELECT COUNT(*) FROM a"), prose))

    def test_a_query_from_an_earlier_question_is_not_used(self):
        self.assertIsNone(closing_text(ASK + ran("1", "SELECT 1") + [{"role": "user", "content": "Thanks"}], SAY))

    def test_going_round_in_circles_ends_the_turn(self):
        same = [m for i in range(3) for m in ran(str(i), "SELECT COUNT(*) FROM a")]
        self.assertIn("SELECT COUNT(*)", closing_text(ASK + same, call("9", "SELECT COUNT(*) FROM a")))
        looking = [m for i in range(3) for m in ran(str(i), "SELECT * FROM a")]
        self.assertEqual(closing_text(ASK + looking, call("9", "SELECT * FROM a")), GAVE_UP)
        many = [m for i in range(MAX_CALLS_PER_TURN) for m in ran(str(i), f"SELECT {i}")]
        self.assertIn(f"SELECT {MAX_CALLS_PER_TURN - 1}", closing_text(ASK + many, call("99", "SELECT 99")))

    def test_an_empty_reply_is_never_shown(self):
        self.assertEqual(closing_text(ASK, {"role": "assistant", "content": None}), GAVE_UP)

    def test_a_reply_that_was_cut_off_is_not_used(self):
        turn = ASK + ran("1", "SELECT COUNT(*) FROM a")
        for reply in (SAY, call("2", "SELECT 2")):
            self.assertIn("COUNT(*)", closing_text(turn, reply, cut_off=True))
            self.assertEqual(closing_text(ASK, reply, cut_off=True), GAVE_UP)

    def test_a_turn_that_changed_data_is_not_replaced_by_a_query(self):
        turn = ran("1", "SELECT 1") + [call("2", "UPDATE a SET b = 1", "write_data"), result("2", "Applied")]
        self.assertIsNone(closing_text(ASK + turn, SAY))


class UnaskedChangeTests(unittest.TestCase):
    TOOLS = [{"type": "function", "function": {"name": name}} for name in ("run_sqlite_readonly", "write_data", "revert_data")]

    def ask(self, question):
        return [{"role": "system", "content": "s"}, {"role": "user", "content": f"Update nothing.\n\nUser question:\n{question}"}]

    def test_tools_that_change_data_need_a_request(self):
        for question in ("How many superheroes are associated with each publisher?", "List the address of each movie", "每个出版社有多少英雄？"):
            self.assertEqual(tools_for(self.ask(question), self.TOOLS), self.TOOLS[:1])
        for question in ("Add a hero called Max", "Please delete the first row", "把第一行删掉"):
            self.assertEqual(tools_for(self.ask(question), self.TOOLS), self.TOOLS)
        follow_up = self.ask("Rename Max to Moe") + [{"role": "user", "content": "User question:\nyes"}]
        self.assertEqual(tools_for(follow_up, self.TOOLS), self.TOOLS)

    def test_an_unasked_change_ends_the_turn(self):
        unasked = call("2", "INSERT INTO a VALUES (1)", "write_data")
        self.assertIn("COUNT(*)", closing_text(self.ask("How many?") + ran("1", "SELECT COUNT(*) FROM a"), unasked))
        self.assertEqual(closing_text(self.ask("How many?"), unasked), GAVE_UP)
        self.assertIsNone(closing_text(self.ask("Insert a row"), unasked))


class ExtractSqlTests(unittest.TestCase):
    def test_a_sentence_is_never_run(self):
        for prose in ("You're welcome! I can help with anything else.", "SELECT query result, not a write operation. Since no data changed, done."):
            self.assertEqual(extract_executable_sql("", prose), "")

    def test_sql_without_a_code_block_still_runs(self):
        self.assertEqual(extract_executable_sql("", "This goes with it: SELECT a FROM b"), "SELECT a FROM b")


class FitMessagesTests(unittest.TestCase):
    def test_long_results_are_cut_and_the_original_is_untouched(self):
        messages = ASK + ran("1", "SELECT 1", "x" * (TOOL_RESULT_CHARS + 1))
        fitted = fit_messages(messages)
        self.assertEqual(fitted[-1]["content"], "x" * TOOL_RESULT_CHARS + CUT_NOTE)
        self.assertEqual(len(messages[-1]["content"]), TOOL_RESULT_CHARS + 1)

    def test_the_oldest_results_go_first(self):
        messages = ASK + [m for i in range(20) for m in ran(str(i), f"SELECT {i}", "x" * TOOL_RESULT_CHARS)]
        contents = [m["content"] for m in fit_messages(messages) if m["role"] == "tool"]
        self.assertEqual(contents[0], DROPPED_NOTE)
        self.assertEqual(contents[-1], "x" * TOOL_RESULT_CHARS)
        self.assertLessEqual(sum(map(len, contents)), ALL_TOOL_RESULTS_CHARS)

    def test_a_repeated_call_is_pointed_out(self):
        fitted = fit_messages(ASK + ran("1", "SELECT 1") + ran("2", "SELECT 1"))
        self.assertFalse(fitted[3]["content"].endswith(REPEAT_NOTE))
        self.assertTrue(fitted[5]["content"].endswith(REPEAT_NOTE))


if __name__ == "__main__":
    unittest.main()
