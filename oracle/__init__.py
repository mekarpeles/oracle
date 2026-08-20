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

DEFAULT_TIMEOUT = 120  # seconds. A round, reasonable-sounding ceiling for a
# check/run command -- not derived from any measurement or requirement.
# Override per-call if a specific check genuinely needs longer.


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
        if applies is not None and _sh(applies, env, cwd=cwd).returncode != 0:
            continue  # this state doesn't apply right now, skip it

        result = _sh(state["check"], env, cwd=cwd)
        if result.returncode == 0:
            continue  # satisfied, move to the next state

        run_result = None
        if "run" in state:
            run_result = _sh(state["run"], env, cwd=cwd)
            result = _sh(state["check"], env, cwd=cwd)
            if result.returncode == 0:
                continue  # run: fixed it
            if "prompt" not in state:
                return _stuck(state["id"], "`run:` did not satisfy the check, and no `prompt:` is defined.",
                               run_result, result)

        pending_when = state.get("pending_when")
        if pending_when and _sh(pending_when, env, cwd=cwd).returncode == 0:
            return {"verdict": "wait", "state": state["id"]}

        if "prompt" not in state:
            return _stuck(state["id"], "check failed, no `run:` or `prompt:` defined for it.", None, result)

        prompt = string.Template(state["prompt"]).safe_substitute(env)
        if state.get("include_output"):
            for label, r in _diagnostics(run_result, result):
                if r.stdout or r.stderr:
                    prompt += f"\n\n--- `{label}:` output ---\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        return {"verdict": "advance", "state": state["id"], "prompt": prompt}

    return {"verdict": "done"}


def _sh(cmd: str, env: dict, cwd: str = None, timeout: int = DEFAULT_TIMEOUT) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", cmd], env=env, cwd=cwd, timeout=timeout,
        capture_output=True, text=True,
    )


def _diagnostics(run_result, result):
    """(label, result) pairs for whichever attempts were actually made, in
    order -- the same two values flow through evaluate() either way, so
    both _stuck() and the include_output prompt-builder read them the same
    way instead of each inventing their own shape for it."""
    pairs = []
    if run_result is not None:
        pairs.append(("run", run_result))
    pairs.append(("check", result))
    return pairs


def _stuck(state_id: str, reason: str, run_result, result) -> dict:
    """An unrecoverable state: check (and maybe run) failed, no prompt to
    hand an agent."""
    out = {"verdict": "error", "state": state_id, "reason": reason}
    for label, r in _diagnostics(run_result, result):
        out[f"{label}_stdout"], out[f"{label}_stderr"] = r.stdout, r.stderr
    return out
