"""Oracle -- a small, domain-agnostic state-machine engine.

Given a list of states (each with a `check` shell command, optionally a
`run` and a `prompt`), `evaluate()` derives the current position fresh every
time from the real world -- nothing is stored, nothing is self-reported.

What a state actually checks (git, an API, a file, anything) is entirely
up to whoever writes the YAML that drives it. This module knows nothing
about any specific domain.
"""
import string
import subprocess


def sh(cmd: str, env: dict, cwd: str = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", cmd], env=env, cwd=cwd, timeout=timeout,
        capture_output=True, text=True,
    )


def evaluate(states: list[dict], env: dict, cwd: str = None) -> dict:
    """Walk states in order. The first one whose check fails (after trying
    `run:` once, if present) is the current position. Returns one of:

      {"verdict": "done"}
      {"verdict": "wait", "state": id}
      {"verdict": "advance", "state": id, "prompt": text}
      {"verdict": "error", "state": id, "reason": text, ...}
    """
    for state in states:
        applies = state.get("applies_when")
        if applies is not None:
            if sh(applies, env, cwd=cwd).returncode != 0:
                continue  # this state doesn't apply right now, skip it

        check = state["check"]
        result = sh(check, env, cwd=cwd)
        run_result = None
        if result.returncode == 0:
            continue  # this state is satisfied, move to the next

        # check failed -- try `run:` once, then re-check
        if "run" in state:
            run_result = sh(state["run"], env, cwd=cwd)
            result = sh(check, env, cwd=cwd)
            if result.returncode == 0:
                continue
            if "prompt" not in state:
                return {
                    "verdict": "error",
                    "state": state["id"],
                    "reason": "`run:` did not satisfy the check, and no `prompt:` is defined.",
                    "run_stdout": run_result.stdout, "run_stderr": run_result.stderr,
                    "check_stdout": result.stdout, "check_stderr": result.stderr,
                }

        pending_when = state.get("pending_when")
        if pending_when and sh(pending_when, env, cwd=cwd).returncode == 0:
            return {"verdict": "wait", "state": state["id"]}

        if "prompt" not in state:
            return {
                "verdict": "error",
                "state": state["id"],
                "reason": "check failed, no `run:` or `prompt:` defined for it.",
                "check_stdout": result.stdout, "check_stderr": result.stderr,
            }

        prompt = string.Template(state["prompt"]).safe_substitute(env)
        if state.get("include_output"):
            if run_result is not None and (run_result.stdout or run_result.stderr):
                prompt += f"\n\n--- `run:` output ---\nstdout:\n{run_result.stdout}\nstderr:\n{run_result.stderr}"
            if result.stdout or result.stderr:
                prompt += f"\n\n--- `check:` output ---\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        return {"verdict": "advance", "state": state["id"], "prompt": prompt}

    return {"verdict": "done"}
