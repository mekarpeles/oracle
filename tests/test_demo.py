"""Runs the Oracle's own canonical demo (demo/oracle.yml) end to end.

This is the "is the framework set up correctly" test -- it proves the
engine + translation approach generalizes to a real, multi-state, multi-
mechanic graph that looks nothing like any one downstream project's
pipeline. Pure filesystem, no network/git/docker, so it's fast and has
zero external dependencies.
"""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

import oracle

DEMO_YAML = Path(__file__).resolve().parent.parent / "demo" / "oracle.yml"


class TestDemo(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.mkdtemp(prefix="oracle-demo-")
        shutil.rmtree(self.workspace)  # workspace state itself is a check
        with open(DEMO_YAML) as f:
            self.states = yaml.safe_load(f)["states"]

    def tearDown(self):
        shutil.rmtree(self.workspace, ignore_errors=True)

    def env(self):
        return {**os.environ, "WORKSPACE": self.workspace}

    def test_full_happy_path_reaches_done(self):
        result = oracle.evaluate(self.states, self.env())
        self.assertEqual(result["verdict"], "advance")
        self.assertEqual(result["state"], "content-written")
        self.assertTrue(os.path.isdir(self.workspace))  # workspace: run

        Path(self.workspace, "content.txt").write_text("hello world")
        result = oracle.evaluate(self.states, self.env())
        # no needs-translation flag -> translated is skipped via applies_when
        self.assertEqual(result["verdict"], "advance")
        self.assertEqual(result["state"], "approved")

        Path(self.workspace, "approval.txt").write_text("PENDING")
        result = oracle.evaluate(self.states, self.env())
        self.assertEqual(result["verdict"], "wait")
        self.assertEqual(result["state"], "approved")

        Path(self.workspace, "approval.txt").write_text("APPROVED")
        result = oracle.evaluate(self.states, self.env())
        self.assertEqual(result["verdict"], "done")
        self.assertTrue(Path(self.workspace, "published.flag").exists())  # published: run

    def test_applies_when_engages_when_translation_requested(self):
        os.makedirs(self.workspace)
        Path(self.workspace, "content.txt").write_text("hello world")
        Path(self.workspace, "needs-translation").touch()

        result = oracle.evaluate(self.states, self.env())
        self.assertEqual(result["verdict"], "advance")
        self.assertEqual(result["state"], "translated")

        Path(self.workspace, "content.es.txt").write_text("hola mundo")
        result = oracle.evaluate(self.states, self.env())
        self.assertEqual(result["state"], "approved")  # correctly moved past translated

    def test_rejected_approval_is_not_pending_and_re_prompts(self):
        os.makedirs(self.workspace)
        Path(self.workspace, "content.txt").write_text("hello world")
        Path(self.workspace, "approval.txt").write_text("REJECTED")

        result = oracle.evaluate(self.states, self.env())
        self.assertEqual(result["verdict"], "advance")  # not wait -- REJECTED isn't PENDING
        self.assertEqual(result["state"], "approved")


if __name__ == "__main__":
    unittest.main()
