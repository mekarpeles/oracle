"""Generic engine tests -- prove oracle.evaluate() is a correct, domain-agnostic
state-machine runner on its own terms. No filesystem-based demo, no git, no
network -- just synthetic inline states.
"""
import os
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
