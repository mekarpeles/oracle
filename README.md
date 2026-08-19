# oracle

A small, domain-agnostic state-machine engine for driving agentic work one
step at a time, instead of handing an agent an entire pipeline's worth of
instructions up front.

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

Wire the `hook` subcommand into a per-agent `.claude/settings.local.json`
(never a shared repo's own `.claude/settings.json` -- that would affect any
human running Claude Code there too):

```json
{
  "hooks": {
    "Stop": [
      { "hooks": [ { "type": "command", "command": "cd /path/to/your/project && oracle hook" } ] }
    ]
  }
}
```

Exit code 2 with the prompt on stderr forces Claude Code to continue
instead of stopping -- verified against a real session, not assumed.

## Develop

```bash
pip install -e ".[dev]"
pytest tests/
```
