# oracle

A small, domain-agnostic state-machine engine for driving agentic work one
step at a time, instead of handing an agent an entire pipeline's worth of
instructions up front.

## What this is a pattern for

"Oracle" names a design pattern for a specific class of agent, not just this
one package. That class: agents with a **lifecycle** rather than a single
conversation -- work that may span restarts, need to be resumed hours or
days later without losing context, and isn't necessarily finishable in one
sitting because it genuinely requires input or oversight from a human or
another coordinator along the way.

An **Oracle agent** is one wired to consult an oracle at exactly the moment
it would otherwise go idle: on every `Stop`, instead of the agent deciding
for itself whether it's done, blocked, or what's next, it asks a small,
external, derived-from-the-real-world source of truth. This package is one
concrete implementation of that pattern for Claude Code -- the pattern
itself (persist state as facts, consult it at the idle boundary, never let
the agent be the sole judge of its own progress) is the reusable part.

## The idea

State is never stored. Every consultation re-derives the current position
fresh from the real world (`git`, an API, a file -- whatever a state's
`check` command actually tests), so an agent can't misreport progress:
`pytest` exit 0 is a fact, not a claim.

A YAML file (`oracle.yml`) describes a graph of states. Each state has:

- `check` -- a shell command; exit 0 means this state is satisfied.
- `run` (optional) -- executed once if `check` fails, then `check` is
  re-run. For deterministic setup steps an agent doesn't need to see.
- `prompt` (optional) -- what to tell the agent if `check` still fails
  after `run`. This is the only place an agent turn is spent.
- `applies_when` (optional) -- skip this state entirely if false.
- `pending_when` (optional) -- if true, park silently (`wait`) instead of
  prompting; for "waiting on a human," not "stuck."

`oracle.py` (this package) is completely agnostic to what any of that
actually checks -- see `demo/oracle.yml` for a self-contained example with
zero relationship to any real project, used as this package's own test of
the engine and the translation approach, independent of any downstream
consumer's pipeline.

## Install

```bash
pip install git+https://github.com/mekarpeles/oracle.git
```

Only `oracle/__init__.py` and `oracle/cli.py` are ever installed -- this
repo's own `tests/`/`demo/` never ship to a consumer.

## Use

```bash
oracle next --yaml oracle.yml [--text]   # evaluate once, print the result
oracle hook                              # same, as a Claude Code Stop hook
```

Wire the `hook` subcommand via **one canonical settings file**, checked into
your project and opted into explicitly at launch with `claude --settings`
-- not a per-directory `.claude/settings.local.json`. That matters: a
directory-based settings file applies to *any* `claude` started there,
agent or human, by design or by accident. An explicit `--settings` flag is
opt-in per invocation instead, and the same one file works for every agent:

```json
{
  "hooks": {
    "Stop": [
      { "hooks": [ { "type": "command", "command": "cd \"$YOUR_PROJECT_DIR\" && oracle hook" } ] }
    ]
  }
}
```

Keep the file itself machine-independent -- reference only environment
variables, never a hardcoded path. Per-agent identity (whatever your
`oracle.yml`'s `context:` requires) is carried entirely by the environment
of whatever process launches `claude`; the hook subprocess inherits it
(verified directly against a real session, not assumed):

```bash
YOUR_PROJECT_DIR=/path/to/your/project ISSUE=42 \
  claude --settings /path/to/your/project/oracle.settings.json "$(oracle next --text)"
```

Exit code 2 with the prompt on stderr forces Claude Code to continue
instead of stopping -- verified against a real session, not assumed.

## Develop

```bash
pip install -e ".[dev]"
pytest tests/
```
