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


def _stuck(state_id: str, reason: str, *attempts: tuple[str, subprocess.CompletedProcess]) -> dict:
    """An unrecoverable state: check (and maybe run) failed, no prompt to
    hand an agent. `attempts` is (label, result) pairs, in the order tried."""
    out = {"verdict": "error", "state": state_id, "reason": reason}
    for label, result in attempts:
        out[f"{label}_stdout"], out[f"{label}_stderr"] = result.stdout, result.stderr
    return out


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
        if applies is not None and sh(applies, env, cwd=cwd).returncode != 0:
            continue  # this state doesn't apply right now, skip it

        result = sh(state["check"], env, cwd=cwd)
        if result.returncode == 0:
            continue  # satisfied, move to the next state

        run_result = None
        if "run" in state:
            run_result = sh(state["run"], env, cwd=cwd)
            result = sh(state["check"], env, cwd=cwd)
            if result.returncode == 0:
                continue  # run: fixed it
            if "prompt" not in state:
                return _stuck(state["id"], "`run:` did not satisfy the check, and no `prompt:` is defined.",
                               ("run", run_result), ("check", result))

        pending_when = state.get("pending_when")
        if pending_when and sh(pending_when, env, cwd=cwd).returncode == 0:
            return {"verdict": "wait", "state": state["id"]}

        if "prompt" not in state:
            return _stuck(state["id"], "check failed, no `run:` or `prompt:` defined for it.", ("check", result))

        prompt = string.Template(state["prompt"]).safe_substitute(env)
        if state.get("include_output"):
            for label, r in (("run", run_result), ("check", result)):
                if r is not None and (r.stdout or r.stderr):
                    prompt += f"\n\n--- `{label}:` output ---\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}"
        return {"verdict": "advance", "state": state["id"], "prompt": prompt}

    return {"verdict": "done"}
