"""Tests for cli.py's decision logic -- possible only because it's now
separated from I/O (reading stdin, writing the attempts file, sys.exit).
No mocking of any of that required.
"""
import os
import shutil
import tempfile
import unittest

from oracle.cli import attempt_count, diagnostic_keys, hook_decision, next_output


class TestNextOutput(unittest.TestCase):
    def test_done(self):
        msg, code = next_output({"verdict": "done"}, text_only=False)
        self.assertIn("DONE", msg)
        self.assertEqual(code, 0)

    def test_wait(self):
        msg, code = next_output({"verdict": "wait", "state": "x"}, text_only=False)
        self.assertIn("WAIT", msg)
        self.assertIn("x", msg)
        self.assertEqual(code, 0)

    def test_advance(self):
        result = {"verdict": "advance", "state": "x", "prompt": "do the thing"}
        msg, code = next_output(result, text_only=False)
        self.assertIn("x", msg)
        self.assertIn("do the thing", msg)
        self.assertEqual(code, 0)

    def test_error_includes_both_run_and_check_output(self):
        result = {"verdict": "error", "state": "x", "reason": "broken",
                  "run_stdout": "run out", "run_stderr": "run err",
                  "check_stdout": "check out", "check_stderr": "check err"}
        msg, code = next_output(result, text_only=False)
        self.assertIn("broken", msg)
        for expected in ("run out", "run err", "check out", "check err"):
            self.assertIn(expected, msg)
        self.assertEqual(code, 1)

    def test_error_shows_a_diagnostic_label_the_printer_never_heard_of(self):
        """The bug this guards: a hardcoded key list silently dropped output
        the engine had already collected. Any *_stdout/*_stderr must render,
        including labels added to the engine after this printer was written."""
        result = {"verdict": "error", "state": "x", "reason": "hung",
                  "applies_when_stdout": "applies out", "pending_when_stderr": "pending err"}
        msg, code = next_output(result, text_only=False)
        self.assertIn("applies out", msg)
        self.assertIn("pending err", msg)
        self.assertEqual(code, 1)

    def test_diagnostics_keep_run_before_check_and_ignore_unrelated_keys(self):
        result = {"verdict": "error", "state": "x", "reason": "r", "prompt": "not a diagnostic",
                  "check_stdout": "c", "run_stdout": "r out", "applies_when_stdout": "a"}
        self.assertEqual(
            diagnostic_keys(result),
            ["run_stdout", "check_stdout", "applies_when_stdout"],
        )

    def test_text_only_advance_is_just_the_prompt(self):
        result = {"verdict": "advance", "state": "x", "prompt": "do the thing"}
        msg, code = next_output(result, text_only=True)
        self.assertEqual(msg, "do the thing")
        self.assertEqual(code, 0)

    def test_text_only_error_still_exits_nonzero(self):
        result = {"verdict": "error", "state": "x", "reason": "broken"}
        msg, code = next_output(result, text_only=True)
        self.assertEqual(msg, "broken")
        self.assertEqual(code, 1)  # a script checking $? must be able to see this

    def test_text_only_done_is_empty(self):
        msg, code = next_output({"verdict": "done"}, text_only=True)
        self.assertEqual(msg, "")

    def test_text_only_wait_is_empty(self):
        msg, code = next_output({"verdict": "wait", "state": "x"}, text_only=True)
        self.assertEqual(msg, "")


class TestHookDecision(unittest.TestCase):
    def test_done_and_wait_say_nothing_and_allow_stop(self):
        for verdict in ("done", "wait"):
            msg, code = hook_decision({"verdict": verdict, "state": "x"})
            self.assertIsNone(msg)
            self.assertEqual(code, 0)

    def test_error_reports_and_allows_stop_rather_than_trapping_the_agent(self):
        result = {"verdict": "error", "state": "x", "reason": "broken"}
        msg, code = hook_decision(result)
        self.assertIn("broken", msg)
        self.assertEqual(code, 0)  # never blocks on an oracle.yml authoring bug

    def test_advance_blocks_with_the_prompt(self):
        result = {"verdict": "advance", "state": "x", "prompt": "do the thing"}
        msg, code = hook_decision(result, attempt_count_fn=lambda state_id: 1)
        self.assertEqual(msg, "do the thing")
        self.assertEqual(code, 2)

    def test_capped_state_allows_stop_instead_of_blocking_forever(self):
        result = {"verdict": "advance", "state": "x", "prompt": "do the thing"}
        msg, code = hook_decision(result, attempt_count_fn=lambda state_id: 31)
        self.assertIn("31 times", msg)
        self.assertEqual(code, 0)  # capped -- allow stop, don't block


class TestAttemptCount(unittest.TestCase):
    """Regression coverage for the real bug a blind code review caught:
    the old implementation wrote back a single-key dict, silently discarding
    every other state's count -- which meant two states thrashing back and
    forth (A, B, A, B, ...) never accumulated past 1 for either one, so the
    cap that exists specifically to catch thrashing could never fire."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old_cwd = os.getcwd()
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self._old_cwd)
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_counts_survive_visiting_a_different_state_in_between(self):
        self.assertEqual(attempt_count("A"), 1)
        self.assertEqual(attempt_count("B"), 1)
        self.assertEqual(attempt_count("A"), 2)  # would have been 1 under the old bug
        self.assertEqual(attempt_count("B"), 2)

    def test_genuine_thrashing_eventually_accumulates_past_the_cap(self):
        from oracle.cli import ATTEMPT_CAP
        counts = [attempt_count(s) for s in (["A", "B"] * (ATTEMPT_CAP + 1))]
        self.assertGreater(max(counts), ATTEMPT_CAP)


if __name__ == "__main__":
    unittest.main()
