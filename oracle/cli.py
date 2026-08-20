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

Each mode is split into a pure decision (given a result, what should be
said and what exit code follows -- no I/O, no sys.exit, easy to unit test)
and a thin shell that performs it. `_load_context` raising SystemExit is
the one exception -- kept in one place rather than threaded as a return
value, since both modes agree a missing context var is fatal either way.
"""
import argparse
import json
import os
import sys

import yaml

import oracle as oracle_engine

ATTEMPT_CAP = 30
ATTEMPT_FILE = ".oracle-attempts.json"


def _check_context(required: list[str]):
    for var in required:
        if var not in os.environ:
            print(f"oracle: missing required env var {var}", file=sys.stderr)
            sys.exit(1)


def _evaluate(yaml_path: str) -> dict:
    with open(yaml_path) as f:
        doc = yaml.safe_load(f)
    _check_context(doc.get("context", []))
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


def _next_output(result: dict, text_only: bool) -> tuple[str, int]:
    """Pure: given a verdict, what to print and what exit code follows."""
    verdict = result["verdict"]

    if text_only:
        if verdict in ("advance", "error"):
            return result.get("prompt") or result.get("reason", ""), 0
        return "", 0

    if verdict == "done":
        return "DONE -- every state satisfied.", 0
    if verdict == "wait":
        return f"WAIT at `{result['state']}` -- parked, no prompt.", 0
    if verdict == "advance":
        return f"POSITION: {result['state']}\n---\n{result['prompt']}", 0

    lines = [f"ERROR at `{result['state']}`: {result['reason']}"]
    for key in ("check_stdout", "check_stderr"):
        if result.get(key):
            lines.append(f"{key}:\n{result[key]}")
    return "\n".join(lines), 1


def _hook_decision(result: dict, attempt_count_fn=_attempt_count) -> tuple[str | None, int]:
    """Pure except for attempt_count_fn, injected so this is testable without
    touching the real attempts file. Returns (stderr message or None, exit code)."""
    verdict = result["verdict"]

    if verdict == "error":
        return f"oracle: ERROR at `{result['state']}`: {result['reason']}", 0
    if verdict in ("done", "wait"):
        return None, 0

    count = attempt_count_fn(result["state"])
    if count > ATTEMPT_CAP:
        return (
            f"oracle: `{result['state']}` blocked {count} times in a row -- "
            f"capping and allowing stop. This needs a human, not another attempt."
        ), 0
    return result["prompt"], 2


def _next(yaml_path: str, text_only: bool):
    result = _evaluate(yaml_path)
    message, code = _next_output(result, text_only)
    print(message)
    if code:
        sys.exit(code)


def _hook():
    sys.stdin.read()  # Claude Code writes the Stop event JSON here; unused, just drained
    result = _evaluate("oracle.yml")
    message, code = _hook_decision(result)
    if message:
        print(message, file=sys.stderr)
    sys.exit(code)  # verified: exit 2 forces Claude Code to continue with stderr as the instruction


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
