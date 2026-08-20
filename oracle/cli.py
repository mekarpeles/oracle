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


def _evaluate(yaml_path: str) -> dict:
    with open(yaml_path) as f:
        doc = yaml.safe_load(f)
    for var in doc.get("context", []):
        if var not in os.environ:
            print(f"oracle: missing required env var {var}", file=sys.stderr)
            sys.exit(1)
    return oracle_engine.evaluate(doc["states"], os.environ.copy(), cwd=os.getcwd())


def _attempt_count(state_id: str) -> int:
    try:
        with open(ATTEMPT_FILE) as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    count = data.get(state_id, 0) + 1
    with open(ATTEMPT_FILE, "w") as f:
        json.dump({state_id: count}, f)  # any position change clears prior states
    return count


def _next(yaml_path: str, text_only: bool):
    result = _evaluate(yaml_path)
    verdict = result["verdict"]

    if text_only:
        print(result.get("prompt") or result.get("reason", "") if verdict in ("advance", "error") else "")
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
        for key in ("check_stdout", "check_stderr"):
            if result.get(key):
                print(f"{key}:\n{result[key]}")
        sys.exit(1)


def _hook():
    sys.stdin.read()  # Claude Code writes the Stop event JSON here; unused, just drained
    result = _evaluate("oracle.yml")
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
    sys.exit(2)  # verified: forces Claude Code to continue with stderr as the instruction


def main():
    ap = argparse.ArgumentParser(prog="oracle")
    sub = ap.add_subparsers(dest="cmd", required=True)
    next_cmd = sub.add_parser("next")
    next_cmd.add_argument("--yaml", default="oracle.yml")
    next_cmd.add_argument("--text", action="store_true", help="print only the raw prompt text")
    sub.add_parser("hook")
    args = ap.parse_args()

    if args.cmd == "next":
        _next(args.yaml, args.text)
    elif args.cmd == "hook":
        _hook()


if __name__ == "__main__":
    main()
