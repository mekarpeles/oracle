#!/usr/bin/env python3
"""Oracle CLI.

`next`  -- evaluate oracle.yml once, print the result (human-readable, or
           `--text` for just the raw prompt -- suitable as an initial prompt).
`hook`  -- same evaluation, wired for Claude Code's `Stop` hook: exit 2 with
           the prompt on stderr forces the agent to continue instead of
           stopping (verified empirically against a real Claude Code
           session -- not assumed from documentation).

State is never stored between runs -- every invocation re-derives the
position fresh via oracle.evaluate(). The only thing persisted across
invocations is a per-state attempt counter, used solely to cap runaway
loops (not `stop_hook_active`, which is true for the rest of a whole
forced-continuation turn rather than per-consultation, so it can't
distinguish "blocked once" from "blocked 30 times in a row").
"""
import argparse
import json
import os
import sys

import yaml

import oracle as oracle_engine

ATTEMPT_CAP = 30
ATTEMPT_FILE = ".oracle-attempts.json"


def _load_and_check_context(yaml_path):
    with open(yaml_path) as f:
        doc = yaml.safe_load(f)
    for var in doc.get("context", []):
        if var not in os.environ:
            print(f"oracle: missing required env var {var}", file=sys.stderr)
            sys.exit(1)
    return doc


def _attempt_count(state_id):
    try:
        with open(ATTEMPT_FILE) as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    count = data.get(state_id, 0) + 1
    with open(ATTEMPT_FILE, "w") as f:
        json.dump({state_id: count}, f)  # any position change clears prior states
    return count


def main():
    ap = argparse.ArgumentParser(prog="oracle")
    sub = ap.add_subparsers(dest="cmd", required=True)
    next_cmd = sub.add_parser("next")
    next_cmd.add_argument("--yaml", default="oracle.yml")
    next_cmd.add_argument("--text", action="store_true", help="print only the raw prompt text")
    sub.add_parser("hook")
    args = ap.parse_args()

    if args.cmd == "next":
        doc = _load_and_check_context(args.yaml)
        result = oracle_engine.evaluate(doc["states"], os.environ.copy(), cwd=os.getcwd())
        verdict = result["verdict"]

        if args.text:
            if verdict in ("done", "wait"):
                print("")
            else:
                print(result.get("prompt") or result.get("reason", ""))
            return

        if verdict == "done":
            print("DONE -- every state satisfied.")
        elif verdict == "wait":
            print(f"WAIT at `{result['state']}` -- parked, no prompt.")
        elif verdict == "advance":
            print(f"POSITION: {result['state']}")
            print(f"---\n{result['prompt']}")
        elif verdict == "error":
            print(f"ERROR at `{result['state']}`: {result['reason']}")
            if result.get("check_stdout"):
                print(f"check stdout:\n{result['check_stdout']}")
            if result.get("check_stderr"):
                print(f"check stderr:\n{result['check_stderr']}")
            sys.exit(1)

    elif args.cmd == "hook":
        try:
            json.loads(sys.stdin.read() or "{}")
        except json.JSONDecodeError:
            pass

        doc = _load_and_check_context("oracle.yml")
        result = oracle_engine.evaluate(doc["states"], os.environ.copy(), cwd=os.getcwd())
        verdict = result["verdict"]

        if verdict in ("done", "wait", "error"):
            if verdict == "error":
                print(f"oracle: ERROR at `{result['state']}`: {result['reason']}", file=sys.stderr)
            sys.exit(0)

        count = _attempt_count(result["state"])
        if count > ATTEMPT_CAP:
            print(
                f"oracle: `{result['state']}` blocked {count} times in a row -- "
                f"capping and allowing stop. This needs a human, not another attempt.",
                file=sys.stderr,
            )
            sys.exit(0)

        print(result["prompt"], file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
