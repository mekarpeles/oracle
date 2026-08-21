#!/usr/bin/env python3
"""Oracle CLI. Start reading at main() -- everything below it is detail.

Two commands:
  next  -- evaluate oracle.yml once and print the result. Human-readable by
           default; --text prints just the raw prompt, suitable to hand to
           an agent as its initial message.
  hook  -- same evaluation, wired for Claude Code's Stop hook. Exit 2 with
           the prompt on stderr forces Claude Code to continue instead of
           stopping (verified against a real session, not assumed from
           documentation); exit 0 lets it stop.

State is never stored between runs -- every invocation re-derives the
position fresh via oracle.evaluate(). The one thing that IS persisted
across invocations is a per-state attempt count, used only to cap runaway
loops (not `stop_hook_active`, which is true for the rest of a whole
forced-continuation turn rather than per-consultation, so it can't tell
"blocked once" from "blocked 30 times in a row").

next_output() and hook_decision() are pure: given a result, what should be
said and what exit code follows. No I/O, no sys.exit -- easy to unit test,
which is the whole reason they're split out from next_command()/hook_command().
"""
import argparse
import json
import os
import sys

import yaml

import oracle as oracle_engine

ATTEMPT_CAP = 30
ATTEMPT_FILE = ".oracle-attempts.json"


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.cmd == "next":
        next_command(args.yaml, args.text)
    elif args.cmd == "hook":
        hook_command()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oracle",
        description="Evaluate an oracle.yml state graph and say what should happen next.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    next_cmd = sub.add_parser(
        "next",
        help="Evaluate once and print the result -- for a human, or to generate an initial prompt.",
    )
    next_cmd.add_argument("--yaml", default="oracle.yml", help="path to the state graph (default: oracle.yml)")
    next_cmd.add_argument("--text", action="store_true", help="print only the raw prompt text, nothing else")

    sub.add_parser(
        "hook",
        help="Evaluate once as a Claude Code Stop hook: exit 2 to force continuation, exit 0 to allow stopping.",
    )
    return parser


def next_command(yaml_path: str, text_only: bool):
    result = load_and_evaluate(yaml_path)
    message, code = next_output(result, text_only)
    print(message)
    if code:
        sys.exit(code)


def hook_command():
    sys.stdin.read()  # Claude Code writes the Stop event JSON here; unused, just drained
    result = load_and_evaluate("oracle.yml")
    message, code = hook_decision(result)
    if message:
        print(message, file=sys.stderr)
    sys.exit(code)  # verified: exit 2 forces Claude Code to continue with stderr as the instruction


def next_output(result: dict, text_only: bool) -> tuple[str, int]:
    verdict = result["verdict"]

    if text_only:
        if verdict in ("advance", "error"):
            return result.get("prompt") or result.get("reason", ""), (1 if verdict == "error" else 0)
        return "", 0

    if verdict == "done":
        return "DONE -- every state satisfied.", 0
    if verdict == "wait":
        return f"WAIT at `{result['state']}` -- parked, no prompt.", 0
    if verdict == "advance":
        return f"POSITION: {result['state']}\n---\n{result['prompt']}", 0

    lines = [f"ERROR at `{result['state']}`: {result['reason']}"]
    for key in diagnostic_keys(result):
        if result.get(key):
            lines.append(f"{key}:\n{result[key]}")
    return "\n".join(lines), 1


def diagnostic_keys(result: dict) -> list[str]:
    """Every *_stdout/*_stderr the engine attached: run: before check: (the
    order they were attempted), then any other label alphabetically.

    Derived from the result rather than hardcoded so that a diagnostic the
    engine bothered to collect can never again be silently dropped here --
    that exact bug (run: output populated but never shown) already shipped
    once, and a hardcoded list would have reintroduced it the moment the
    engine started reporting applies_when:/pending_when: timeouts."""
    preferred = ["run_stdout", "run_stderr", "check_stdout", "check_stderr"]
    rest = sorted(k for k in result
                  if k.endswith(("_stdout", "_stderr")) and k not in preferred)
    return [k for k in preferred if k in result] + rest


def hook_decision(result: dict, attempt_count_fn=None) -> tuple[str | None, int]:
    """attempt_count_fn is injected so this is testable without touching the
    real attempts file -- defaults to the real one."""
    attempt_count_fn = attempt_count_fn or attempt_count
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


def load_and_evaluate(yaml_path: str) -> dict:
    with open(yaml_path) as f:
        doc = yaml.safe_load(f)
    check_context(doc.get("context", []))
    return oracle_engine.evaluate(doc["states"], os.environ.copy(), cwd=os.getcwd())


def check_context(required: list[str]):
    for var in required:
        if var not in os.environ:
            print(f"oracle: missing required env var {var}", file=sys.stderr)
            sys.exit(1)


def attempt_count(state_id: str) -> int:
    try:
        with open(ATTEMPT_FILE) as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    data[state_id] = data.get(state_id, 0) + 1  # every OTHER state's count is kept, not just this one
    with open(ATTEMPT_FILE, "w") as f:
        json.dump(data, f)
    return data[state_id]


if __name__ == "__main__":
    main()
