"""Tests for cli.py's decision logic -- possible only because it's now
separated from I/O (reading stdin, writing the attempts file, sys.exit).
No mocking of any of that required.
"""
import unittest

from oracle.cli import _hook_decision, _next_output


class TestNextOutput(unittest.TestCase):
    def test_done(self):
        msg, code = _next_output({"verdict": "done"}, text_only=False)
        self.assertIn("DONE", msg)
        self.assertEqual(code, 0)

    def test_wait(self):
        msg, code = _next_output({"verdict": "wait", "state": "x"}, text_only=False)
        self.assertIn("WAIT", msg)
        self.assertIn("x", msg)
        self.assertEqual(code, 0)

    def test_advance(self):
        result = {"verdict": "advance", "state": "x", "prompt": "do the thing"}
        msg, code = _next_output(result, text_only=False)
        self.assertIn("x", msg)
        self.assertIn("do the thing", msg)
        self.assertEqual(code, 0)

    def test_error_exits_nonzero_and_includes_check_output(self):
        result = {"verdict": "error", "state": "x", "reason": "broken",
                  "check_stdout": "out", "check_stderr": "err"}
        msg, code = _next_output(result, text_only=False)
        self.assertIn("broken", msg)
        self.assertIn("out", msg)
        self.assertIn("err", msg)
        self.assertEqual(code, 1)

    def test_text_only_advance_is_just_the_prompt(self):
        result = {"verdict": "advance", "state": "x", "prompt": "do the thing"}
        msg, code = _next_output(result, text_only=True)
        self.assertEqual(msg, "do the thing")

    def test_text_only_done_is_empty(self):
        msg, code = _next_output({"verdict": "done"}, text_only=True)
        self.assertEqual(msg, "")

    def test_text_only_wait_is_empty(self):
        msg, code = _next_output({"verdict": "wait", "state": "x"}, text_only=True)
        self.assertEqual(msg, "")


class TestHookDecision(unittest.TestCase):
    def test_done_and_wait_say_nothing_and_allow_stop(self):
        for verdict in ("done", "wait"):
            msg, code = _hook_decision({"verdict": verdict, "state": "x"})
            self.assertIsNone(msg)
            self.assertEqual(code, 0)

    def test_error_reports_and_allows_stop_rather_than_trapping_the_agent(self):
        result = {"verdict": "error", "state": "x", "reason": "broken"}
        msg, code = _hook_decision(result)
        self.assertIn("broken", msg)
        self.assertEqual(code, 0)  # never blocks on an oracle.yml authoring bug

    def test_advance_blocks_with_the_prompt(self):
        result = {"verdict": "advance", "state": "x", "prompt": "do the thing"}
        msg, code = _hook_decision(result, attempt_count_fn=lambda state_id: 1)
        self.assertEqual(msg, "do the thing")
        self.assertEqual(code, 2)

    def test_capped_state_allows_stop_instead_of_blocking_forever(self):
        result = {"verdict": "advance", "state": "x", "prompt": "do the thing"}
        msg, code = _hook_decision(result, attempt_count_fn=lambda state_id: 31)
        self.assertIn("31 times", msg)
        self.assertEqual(code, 0)  # capped -- allow stop, don't block


if __name__ == "__main__":
    unittest.main()
