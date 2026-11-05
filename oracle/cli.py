#!/usr/bin/env python3
"""Oracle CLI. Start reading at main() -- everything below it is detail.

Two commands:
  next  -- evaluate oracle.yml once and print the result. Human-readable by
           default; --text prints just the raw prompt, suitable to hand to
           an agent as its initial message.
  hook  -- Claude Code Stop hook. Self-gates by agent role (`agents whoami`),
           resolves this repo's <root>/.claude/oracle/<role>.yml, and evaluates
           it. Exit 2 with the prompt on stderr forces Claude Code to continue
           instead of stopping (verified against a real session, not assumed
           from documentation); exit 0 lets it stop. Fails OPEN on any error
           (not an oracle agent, no spec, bad yml, missing gh/git) -> exit 0, so
           it is safe to wire ambiently across every session. See hook_command.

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
import hashlib
import json
import os
import subprocess
import sys
import tempfile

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
        help="Claude Code Stop hook: role-gate via `agents whoami`, evaluate <root>/.claude/oracle/<role>.yml, "
        "exit 2 to force continuation / exit 0 to allow stopping. Fails open on any error.",
    )
    return parser


def next_command(yaml_path: str, text_only: bool):
    result = load_and_evaluate(yaml_path)
    message, code = next_output(result, text_only)
    print(message)
    if code:
        sys.exit(code)


def hook_command():
    """Claude Code Stop hook. Safe to run on ANY session, because it self-gates.

    Contract (owned by the oracle-mode design; see README):
      1. ROLE-GATE  -- `agents whoami` .type; not ada/lead, or whoami
         absent/errors -> exit 0 (an ambient user-settings wire is inert off
         an oracle agent).
      2. SPEC RESOLVE -- git repo root -> <root>/.claude/oracle/<role>.yml;
         not a git repo, or no spec for this role -> exit 0.
      3. EVALUATE   -- walk the checklist; terminal (all met, or a blocked-
         escape) -> exit 0. Else the first unmet actionable item -> exit 2 with
         its instruction on stderr (Claude Code's continuation prompt).
      4. FAIL OPEN  -- any exception / failed check / malformed yml / missing
         dep (gh, git, whoami, network) -> exit 0. The ONLY route to exit 2 is a
         cleanly-evaluated unmet actionable item. Never crash, never block on
         error.
      5. EXIT       -- 0 allows the stop and is SILENT; 2 blocks it and its
         stderr becomes the next prompt (surface only the first unmet item).
      6. READ-ONLY  -- no writes/pushes/labels; the only persisted byte is a
         runaway-loop counter in the temp dir, never in the repo.
    """
    try:
        _drain_stdin()
        role = _hook_role()
        if role not in ("ada", "lead"):
            sys.exit(0)  # not an oracle agent -> the ambient wire is inert here
        spec = _hook_spec_path(role)
        if spec is None:
            sys.exit(0)  # not a git repo, or no spec for this role
        result = _evaluate_spec(spec)
        message, code = hook_decision(result, attempt_count_fn=_hook_attempt_counter(spec))
        if code == 2 and message:
            print(message, file=sys.stderr)  # becomes Claude Code's continuation prompt
            sys.exit(2)
        sys.exit(0)  # allow the stop, silently (keep a clean stop clean)
    except SystemExit:
        raise  # our own deliberate 0/2
    except BaseException:
        sys.exit(0)  # fail open: a hook that can wedge a session is worse than one that under-enforces


def _drain_stdin():
    try:
        sys.stdin.read()  # Claude Code writes the Stop event JSON here; unused, just drained
    except Exception:
        pass


def _hook_role() -> str | None:
    """This session's agent type via `agents whoami --json`, or None if the tool
    is absent/errors or the session is unbound (both => fail open to allow-stop)."""
    try:
        out = subprocess.run(
            ["agents", "whoami", "--json"], capture_output=True, text=True, timeout=30, check=True
        ).stdout
        return (json.loads(out).get("type") or "").strip().lower() or None
    except Exception:
        return None


def _hook_spec_path(role: str) -> str | None:
    """<git-root>/.claude/oracle/<role>.yml, or None if not in a git repo or the
    spec is absent. (Known seam: a lead launched off-repo has no git root, so its
    oracle never fires -- resolve-by-config is a later refinement, documented in
    the oracle-mode PR; here it simply fails open rather than crashing.)"""
    try:
        root = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=10, check=True
        ).stdout.strip()
    except Exception:
        return None
    path = os.path.join(root, ".claude", "oracle", f"{role}.yml")
    return path if os.path.isfile(path) else None


def _evaluate_spec(spec_path: str) -> dict:
    """Load a role spec and walk it. Unlike load_and_evaluate(), this never
    sys.exit()s on missing context -- in the hook path every failure must fail
    open (exit 0) rather than exit 1."""
    with open(spec_path) as f:
        doc = yaml.safe_load(f)
    states = doc.get("states") if isinstance(doc, dict) else None
    if not states:
        raise ValueError(f"spec {spec_path} has no states")
    return oracle_engine.evaluate(states, os.environ.copy(), cwd=os.getcwd())


def _hook_attempt_counter(spec_path: str):
    """A per-repo runaway-loop counter kept in the temp dir -- NEVER in the repo.
    The hook is read-only w.r.t. the working tree: writing a sidecar into cwd
    would itself dirty the tree an ada checklist is watching, so the count lives
    in the temp dir keyed by the spec's directory."""
    # Key on the spec FILE path, not its dir: ada.yml and lead.yml share a dir,
    # and keying on the dir would merge their runaway counts for colliding
    # state-ids across the two role checklists.
    key = hashlib.sha1(os.path.abspath(spec_path).encode()).hexdigest()[:16]
    path = os.path.join(tempfile.gettempdir(), f"oracle-attempts-{key}.json")

    def _count(state_id: str) -> int:
        try:
            with open(path) as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = {}  # valid JSON but wrong shape -> reset
        except Exception:
            # Missing, corrupt (bad UTF-8/JSON), or unreadable. Reset to {} and
            # let the write below SELF-REPAIR the file -- a narrow except here
            # (FileNotFoundError/JSONDecodeError only) would let a corrupt file
            # escape unrepaired and leave the oracle permanently inert for this
            # repo (every subsequent stop fails open) until a human deletes it.
            data = {}
        data[state_id] = int(data.get(state_id, 0)) + 1  # every other state's count is kept
        try:
            with open(path, "w") as f:
                json.dump(data, f)
        except Exception:
            pass  # a counter we can't persist just under-counts; never fatal
        return data[state_id]

    return _count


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
