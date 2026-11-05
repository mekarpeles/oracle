"""Tests for cli.py's decision logic -- possible only because it's now
separated from I/O (reading stdin, writing the attempts file, sys.exit).
No mocking of any of that required.
"""
import hashlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

from oracle import cli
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


class TestHookCommandFailsOpen(unittest.TestCase):
    """The Stop hook runs on EVERY stop of EVERY session, so the one thing it
    must never do is wedge a session. These feed it each failure mode and watch
    it actually exit 0 -- not just assert the happy path. The ONLY route to
    exit 2 is a cleanly-evaluated unmet actionable item (the last test)."""

    def _run_hook(self) -> tuple[int, str]:
        """Invoke hook_command, returning (exit_code, stderr). stdin is drained
        by the hook, so give it something non-blocking."""
        err = io.StringIO()
        with mock.patch.object(cli.sys, "stdin", io.StringIO("{}")), redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                cli.hook_command()
        code = cm.exception.code or 0
        return code, err.getvalue()

    def test_non_oracle_session_allows_stop(self):
        # (a) whoami resolves, but not an ada/lead -> inert, exit 0.
        with mock.patch.object(cli, "_hook_role", return_value="claude"):
            code, err = self._run_hook()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")  # silent on allow-stop

    def test_missing_whoami_or_gh_allows_stop(self):
        # (d) `agents whoami` absent / errors -> role None -> exit 0.
        with mock.patch.object(cli, "_hook_role", return_value=None):
            code, _ = self._run_hook()
        self.assertEqual(code, 0)

    def test_no_spec_for_repo_allows_stop(self):
        # (b) an oracle agent, but the repo has no <role>.yml -> exit 0.
        with mock.patch.object(cli, "_hook_role", return_value="ada"), \
             mock.patch.object(cli, "_hook_spec_path", return_value=None):
            code, _ = self._run_hook()
        self.assertEqual(code, 0)

    def test_malformed_spec_allows_stop(self):
        # (c) the spec resolves but blows up on evaluation -> exit 0, no crash.
        with mock.patch.object(cli, "_hook_role", return_value="ada"), \
             mock.patch.object(cli, "_hook_spec_path", return_value="/tmp/ada.yml"), \
             mock.patch.object(cli, "_evaluate_spec", side_effect=ValueError("bad yaml")):
            code, _ = self._run_hook()
        self.assertEqual(code, 0)

    def test_real_unmet_actionable_item_blocks_with_the_prompt(self):
        # positive: a clean advance verdict -> exit 2, stderr IS the prompt.
        advance = {"verdict": "advance", "state": "tree-clean", "prompt": "commit your work"}
        with mock.patch.object(cli, "_hook_role", return_value="ada"), \
             mock.patch.object(cli, "_hook_spec_path", return_value="/tmp/ada.yml"), \
             mock.patch.object(cli, "_evaluate_spec", return_value=advance):
            code, err = self._run_hook()
        self.assertEqual(code, 2)
        self.assertIn("commit your work", err)

    def test_real_malformed_spec_file_allows_stop(self):
        # end-to-end with the REAL _evaluate_spec (not a mocked ValueError): a
        # genuinely unparseable spec on disk must still exit 0 via the top-level
        # net. Goes RED if that net is removed.
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        spec = os.path.join(d, "ada.yml")
        with open(spec, "w") as f:
            f.write("states: [unterminated\n")
        with mock.patch.object(cli, "_hook_role", return_value="ada"), \
             mock.patch.object(cli, "_hook_spec_path", return_value=spec):
            code, _ = self._run_hook()
        self.assertEqual(code, 0)


class TestHookRoleFailsOpen(unittest.TestCase):
    """_hook_role's INTERNAL try/except is the fail-open for a missing/erroring
    `agents` tool. These call the REAL _hook_role and drive subprocess.run through
    each failure mode -- so they go RED if that guard is removed, instead of
    staying vacuously green (the class of bug this whole pass is closing)."""

    def _role(self, **run_kw):
        with mock.patch.object(cli.subprocess, "run", **run_kw):
            return cli._hook_role()

    def test_missing_agents_binary(self):
        self.assertIsNone(self._role(side_effect=FileNotFoundError("agents")))

    def test_nonzero_exit_from_whoami(self):
        self.assertIsNone(self._role(side_effect=subprocess.CalledProcessError(1, ["agents"])))

    def test_whoami_timeout(self):
        self.assertIsNone(self._role(side_effect=subprocess.TimeoutExpired(["agents"], 30)))

    def test_malformed_json_stdout(self):
        ok = subprocess.CompletedProcess(["agents"], 0, stdout="not json{", stderr="")
        self.assertIsNone(self._role(return_value=ok))

    def test_happy_path_returns_type(self):
        # positive control: a real JSON type must come through (so the above
        # Nones mean "fail-open fired", not "_hook_role always returns None").
        ok = subprocess.CompletedProcess(["agents"], 0, stdout='{"type":"ADA"}', stderr="")
        self.assertEqual(self._role(return_value=ok), "ada")


class TestEvaluateSpecFailsOpenOnRealYaml(unittest.TestCase):
    """Feed _evaluate_spec REAL malformed specs (not a mocked ValueError); each
    must raise, which the hook turns into exit 0. Covers the other half of the
    vacuity gap the reviewer flagged."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _spec(self, text):
        p = os.path.join(self.dir, "role.yml")
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_nonexistent_file_raises(self):
        with self.assertRaises(Exception):
            cli._evaluate_spec(os.path.join(self.dir, "nope.yml"))

    def test_unparseable_yaml_raises(self):
        with self.assertRaises(Exception):
            cli._evaluate_spec(self._spec("states: [unterminated\n"))

    def test_yaml_that_is_a_list_hits_the_dict_guard(self):
        with self.assertRaises(ValueError):
            cli._evaluate_spec(self._spec("- just\n- a list\n"))

    def test_yaml_that_is_a_scalar_hits_the_dict_guard(self):
        with self.assertRaises(ValueError):
            cli._evaluate_spec(self._spec("just a string\n"))

    def test_empty_states_raises(self):
        with self.assertRaises(ValueError):
            cli._evaluate_spec(self._spec("states: []\n"))


class TestHookAttemptCounter(unittest.TestCase):
    """The two code fixes: a per-spec-FILE key (ada.yml/lead.yml don't collide)
    and self-repair of a corrupt counter (else the oracle goes permanently inert
    for a repo until a human deletes the file)."""

    def _counter_path(self, spec_path):
        key = hashlib.sha1(os.path.abspath(spec_path).encode()).hexdigest()[:16]
        p = os.path.join(tempfile.gettempdir(), f"oracle-attempts-{key}.json")
        self.addCleanup(lambda: os.path.exists(p) and os.remove(p))
        return p

    def test_distinct_counter_per_spec_file(self):
        base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, base, True)
        d = os.path.join(base, ".claude", "oracle")
        os.makedirs(d)
        ada, lead = os.path.join(d, "ada.yml"), os.path.join(d, "lead.yml")
        self._counter_path(ada)
        self._counter_path(lead)
        ca, cl = cli._hook_attempt_counter(ada), cli._hook_attempt_counter(lead)
        self.assertEqual(ca("tree-clean"), 1)
        self.assertEqual(cl("tree-clean"), 1)  # 2 if they shared a file (old dir key)
        self.assertEqual(ca("tree-clean"), 2)

    def test_corrupt_counter_self_heals(self):
        spec = os.path.join(tempfile.gettempdir(), "zz_oracle_spec_ada.yml")
        path = self._counter_path(spec)
        with open(path, "wb") as f:
            f.write(b"\xff\xfe not valid json or utf-8")  # corrupt on disk
        count = cli._hook_attempt_counter(spec)
        self.assertEqual(count("tree-clean"), 1)  # still evaluates (does not raise)
        with open(path) as f:
            self.assertEqual(json.load(f), {"tree-clean": 1})  # file repaired for next time


class TestHookSpecResolution(unittest.TestCase):
    """Exercise the REAL _hook_spec_path (no mocks) so its own fail-open paths
    are covered, not just the orchestration above."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self._old = os.getcwd()
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self._old)
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_not_a_git_repo_returns_none(self):
        self.assertIsNone(cli._hook_spec_path("ada"))

    def test_git_repo_without_spec_returns_none(self):
        subprocess.run(["git", "init", "-q"], cwd=self.dir, check=True)
        self.assertIsNone(cli._hook_spec_path("ada"))

    def test_git_repo_with_spec_returns_path(self):
        subprocess.run(["git", "init", "-q"], cwd=self.dir, check=True)
        spec_dir = os.path.join(self.dir, ".claude", "oracle")
        os.makedirs(spec_dir)
        spec = os.path.join(spec_dir, "ada.yml")
        with open(spec, "w") as f:
            f.write("states: []\n")
        self.assertEqual(os.path.realpath(cli._hook_spec_path("ada")), os.path.realpath(spec))


if __name__ == "__main__":
    unittest.main()
