"""Generic engine tests -- prove oracle.evaluate() is a correct, domain-agnostic
state-machine runner on its own terms. No filesystem-based demo, no git, no
network -- just synthetic inline states.
"""
import os
import tempfile
import unittest
import unittest.mock

import oracle


class TestEngineMechanics(unittest.TestCase):
    def test_all_states_passing_is_done(self):
        states = [{"id": "a", "check": "true"}, {"id": "b", "check": "true"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "done")

    def test_first_failing_state_with_prompt_advances(self):
        states = [
            {"id": "a", "check": "true"},
            {"id": "b", "check": "false", "prompt": "do the b thing"},
            {"id": "c", "check": "true"},
        ]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "advance")
        self.assertEqual(result["state"], "b")
        self.assertEqual(result["prompt"], "do the b thing")

    def test_run_is_tried_before_prompting(self):
        marker = tempfile.mktemp()
        states = [{
            "id": "a", "check": f"[ -f {marker} ]", "run": f"touch {marker}",
            "prompt": "should never see this",
        }]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "done")
        os.remove(marker)

    def test_run_failing_falls_through_to_prompt(self):
        states = [{"id": "a", "check": "false", "run": "false", "prompt": "run could not fix it"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "advance")
        self.assertEqual(result["prompt"], "run could not fix it")

    def test_check_failing_with_no_run_or_prompt_is_an_error(self):
        result = oracle.evaluate([{"id": "a", "check": "false"}], env={})
        self.assertEqual(result["verdict"], "error")
        self.assertEqual(result["state"], "a")

    def test_applies_when_false_skips_the_state_entirely(self):
        states = [
            {"id": "a", "check": "false", "applies_when": "false", "prompt": "should never fire"},
            {"id": "b", "check": "true"},
        ]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "done")

    def test_applies_when_true_does_not_skip(self):
        states = [{"id": "a", "check": "false", "applies_when": "true", "prompt": "correctly fires"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "advance")
        self.assertEqual(result["prompt"], "correctly fires")

    def test_pending_when_produces_wait_not_advance(self):
        states = [{"id": "a", "check": "false", "pending_when": "true", "prompt": "should not be used"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "wait")
        self.assertEqual(result["state"], "a")

    def test_prompt_variables_substitute_from_env_dict_not_process_environ(self):
        states = [{"id": "a", "check": "false", "prompt": "value is $THING"}]
        result = oracle.evaluate(states, env={"THING": "42"})
        self.assertIn("value is 42", result["prompt"])

    def test_include_output_prefers_run_output_over_empty_check_output(self):
        states = [{
            "id": "a", "check": "false", "run": "echo 'the real error' >&2; false",
            "prompt": "fix it", "include_output": True,
        }]
        result = oracle.evaluate(states, env={})
        self.assertIn("the real error", result["prompt"])


class TestTimeout(unittest.TestCase):
    """A hanging command used to crash the whole process with a raw
    TimeoutExpired traceback. It must instead become a clean `error` verdict:
    a timeout means the world could not be READ, which is not the same as
    reading it and finding the state unsatisfied."""

    def setUp(self):
        patch = unittest.mock.patch.object(oracle, "DEFAULT_TIMEOUT", 0.3)
        patch.start()
        self.addCleanup(patch.stop)

    def test_hanging_check_is_an_error_not_a_crash(self):
        states = [{"id": "slow", "check": "sleep 30", "prompt": "should not be handed out"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "error")
        self.assertEqual(result["state"], "slow")

    def test_hanging_check_never_produces_a_prompt(self):
        """The dangerous failure: treating a timeout as a failed check would
        tell an agent to do work that may already be done."""
        states = [{"id": "slow", "check": "sleep 30", "prompt": "do the work again"}]
        result = oracle.evaluate(states, env={})
        self.assertNotEqual(result["verdict"], "advance")
        self.assertNotIn("do the work again", str(result))

    def test_timeout_reason_names_the_command_and_the_limit(self):
        states = [{"id": "slow", "check": "sleep 30", "prompt": "x"}]
        result = oracle.evaluate(states, env={})
        self.assertIn("sleep 30", result["reason"])
        self.assertIn("0.3", result["reason"])

    def test_timeout_output_is_decoded_text_not_bytes(self):
        """TimeoutExpired carries bytes even under text=True (verified against
        the real subprocess module), so an undecoded stream would leak
        b'...' reprs straight into an error report."""
        states = [{"id": "slow", "check": "echo partial; sleep 30", "prompt": "x"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["check_stdout"], "partial\n")
        self.assertNotIn("b'", result["check_stdout"])

    def test_hanging_run_is_labelled_run_not_check(self):
        """Reporting the wrong command as the one that hung is worse than
        reporting none, so the label travels with the timeout."""
        states = [{"id": "slow", "check": "false", "run": "sleep 30", "prompt": "x"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "error")
        self.assertIn("`run:`", result["reason"])
        self.assertIn("run_stdout", result)

    def test_hanging_applies_when_is_labelled_applies_when(self):
        states = [{"id": "slow", "check": "true", "applies_when": "sleep 30"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "error")
        self.assertIn("`applies_when:`", result["reason"])

    def test_hanging_pending_when_is_labelled_pending_when(self):
        states = [{"id": "slow", "check": "false", "pending_when": "sleep 30", "prompt": "x"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "error")
        self.assertIn("`pending_when:`", result["reason"])

    def test_a_timeout_in_a_later_state_still_reports_that_state(self):
        states = [
            {"id": "fine", "check": "true"},
            {"id": "slow", "check": "sleep 30", "prompt": "x"},
        ]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["state"], "slow")

    def test_a_skipped_slow_state_does_not_time_out_the_whole_run(self):
        """applies_when: false short-circuits before check: runs, so a slow
        check in an inapplicable state must never be executed at all."""
        states = [{"id": "skipped", "check": "sleep 30", "applies_when": "false"}]
        result = oracle.evaluate(states, env={})
        self.assertEqual(result["verdict"], "done")


if __name__ == "__main__":
    unittest.main()
