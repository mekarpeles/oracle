# oracle

<p align="center">
  <img src="docs/oracle.webp" alt="Oracle" width="400" height="400">
</p>

*The Oracle helps agents convert hard-earned lessons into repeatable process.*

A small, domain-agnostic state-machine engine for driving agentic work one
step at a time, instead of handing an agent an entire pipeline's worth of
instructions up front.

It's a tool for agents to **develop** workflows, not just follow them -- to
encode and maintain a state machine *as they work it out*, instead of vibing
it. An agent writes its own process down as states as it goes, and refines
that machine when the first draft turns out wrong: adding, reordering, or
fixing states. The workflow isn't handed down once up front; it's developed
alongside the work it drives, and consulted whenever the agent would
otherwise stop.

That it *can't* be vibed is the point. Every state is a `check` that has to
pass against the real world -- `git`, an API, a file on disk -- so a step
counts as done only when something outside the agent says so: the check is
*run*, never taken on the agent's word. The machine becomes a record of what
is actually true, not a story the agent tells itself about its progress.

## Quickstart

Everything below actually ran -- this is real output, not a mockup.

`demo/oracle.yml` describes a tiny "publish a document" flow. One required
variable, `WORKSPACE` (a scratch directory), and four states.

Nothing exists yet:

```
$ WORKSPACE=/tmp/ws oracle next
POSITION: content-written
---
Write the document body to /tmp/ws/content.txt.
```

Write it, and ask again -- `oracle` re-checks the real world, it doesn't
remember what it told you last time:

```
$ echo "hello, this is the document" > /tmp/ws/content.txt
$ WORKSPACE=/tmp/ws oracle next
POSITION: approved
---
/tmp/ws/content.txt is ready for review. Write APPROVED or REJECTED
to /tmp/ws/approval.txt yourself if you are the reviewer, or wait
for one to be provided.
```

A human writes `PENDING` -- this state is not satisfied, but it's not
stuck either, so it parks silently instead of repeating the prompt:

```
$ echo PENDING > /tmp/ws/approval.txt
$ WORKSPACE=/tmp/ws oracle next
WAIT at `approved` -- parked, no prompt.
```

Approved, and there's nothing left:

```
$ echo APPROVED > /tmp/ws/approval.txt
$ WORKSPACE=/tmp/ws oracle next
DONE -- every state satisfied.
```

That's the whole tool. Everything else in this README is either the
vocabulary those four outputs are drawn from, or how to wire `oracle` into
a real Claude Code agent instead of running it by hand.

## The four things that can happen

Every `oracle next` or `oracle hook` call ends in exactly one of these.
This is the entire vocabulary of the system -- everything else reacts to
one of these four:

| Verdict | Meaning | What you saw above |
|---|---|---|
| `done` | Every state's `check` passed. | `DONE -- every state satisfied.` |
| `advance` | A state isn't satisfied and has something to say. | `POSITION: content-written` / `POSITION: approved` |
| `wait` | Not satisfied, but not stuck -- waiting on something outside the agent's control. Parks silently rather than repeating itself. | `WAIT at \`approved\`` |
| `error` | A state has no way forward at all (its `check` failed, there's no `run:` to try, and no `prompt:` to hand anyone). An `oracle.yml` authoring bug, not something to retry. | (not shown above) |

## How a state is described

A YAML file (`oracle.yml`) describes a graph of states, evaluated in order.
State is never stored -- every call re-derives the current position fresh
from the real world (`git`, an API, a file -- whatever a state's `check`
command actually tests), so an agent can't misreport progress: `pytest`
exit 0 is a fact, not a claim.

Each state has:

- `check` -- a shell command; exit 0 means this state is satisfied.
- `run` (optional) -- executed once if `check` fails, then `check` is
  re-run. For deterministic setup steps an agent doesn't need to see (in
  the quickstart above, creating the workspace directory itself is a `run:`
  step -- you never saw a prompt for it, because nothing went wrong).
- `prompt` (optional) -- what to tell the agent if `check` still fails
  after `run`. This is the only place an agent turn is spent.
- `applies_when` (optional) -- skip this state entirely if false.
- `pending_when` (optional) -- if true, produce `wait` instead of
  `advance`; for "waiting on a human," not "stuck."
- `include_output` (optional) -- append the `check`/`run` stdout and stderr
  to the prompt, so the agent sees *why* a check failed, not just that it did.

The file also has a top-level `context:` -- the environment variables every
command may assume exist. `oracle` refuses to run if any is missing: an agent
should fail loudly on a misconfigured launch, not derive a position from half
its inputs. Each command gets a 120s ceiling, and a command that *times out*
is an `error`, never a failed check -- a world it couldn't read is categorically
different from one it read and found unsatisfied, and guessing between them is
the exact failure this engine exists to prevent.

`oracle` itself never knows what any of this actually checks -- that's the
whole point. `demo/oracle.yml` (above) has zero relationship to any real
project; it's this package's own proof that the engine and the translation
approach generalize, not a template to copy.

## Writing a good oracle.yml

The engine is trivial; all the leverage is in the states you write. The
discipline, and the reason a machine like this can't be vibed:

- **Every `check` is a fact, not a feeling.** Prefer something the agent
  cannot fabricate -- `pytest` exit 0, a file on disk, `gh pr view` reporting a
  merged state -- over anything that amounts to the agent asserting its own
  progress. If a `check` can pass while the real work is undone, it is the
  wrong check.
- **Order is the plan.** States are walked top to bottom and the first
  unsatisfied one wins, so their order *is* the workflow: setup before the
  work, the work before review, review before publish.
- **Separate mechanical from judgment.** A step that just needs *doing*
  deterministically is a `run:` with no `prompt:` -- the agent never sees it.
  A step that needs the agent to *think* earns a `prompt:`. Spend agent turns
  only where judgment is actually required.
- **Make "waiting on a human" a real state, not a dead end.** Use
  `pending_when` so the machine parks quietly instead of nagging, and keep that
  state's `prompt:` actionable for whoever *can* unblock it.
- **Grow it as you learn.** The first draft of a workflow is usually wrong in
  places you only find by running it. Adding, reordering, and fixing states as
  the work teaches you the real steps *is* the point -- that maintenance is the
  job, not a sign the first draft failed.

## Install

```bash
pip install git+https://github.com/mekarpeles/oracle.git
```

Only `oracle/__init__.py` and `oracle/cli.py` are ever installed -- this
repo's own `tests/`/`demo/` never ship to a consumer.

## Wiring into a real Claude Code agent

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

The one thing `oracle` persists between calls is a small per-state attempt
count in `.oracle-attempts.json`. If a single state blocks 30 times in a row,
it stops forcing continuation and hands back to a human -- a runaway loop is
capped, never infinite. Add `.oracle-attempts.json` to your `.gitignore`.

## Why not just a big markdown file?

Most agent "process" lives in a long markdown file, and two things go wrong
with that:

- **There's too much to know what matters, when.** The whole file is present
  at once, but nothing tells the agent *which* few lines apply at this exact
  point in the work.
- **It's read once, then forgotten.** The agent reads it up front, works for a
  while, hits a context compaction -- and now has no signal, no trigger, no
  reason to ever re-read it. The rule it needs is still in the file and no
  longer in its head.

An oracle is the missing trigger. At the idle boundary it re-reads the world
and hands back *only* the slice that applies right now -- the next step, and
nothing else. Think of it as a compass: it doesn't march the agent anywhere,
it tells it where it is in the process so it can course-correct, and because
the position is derived from facts, "where am I" is an answer rather than a
guess.

It's deliberately a middleground, not a rigid flow. The agent writes the
process down in natural language as it discovers it -- including adding a new
state the first time something unexpected happens (the unplanned stop-light on
a drive it had otherwise mapped). Each step that proves flaky can later be
hardened into code; the steps that already work are left alone. That is how a
hard-earned lesson becomes a step every future run takes automatically.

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

An oracle is ~~necessary~~ useful for ordered, repeatable process, but not by
itself sufficient to force it. It answers *what* should happen and *where you are*;
making the agent act on that answer is a separate, deterministic job for the
Stop hook -- or a script, schedule, or webhook. Oracle doesn't move the
agent's feet; it makes sure that when the agent moves, it knows which step is
next and can tell when it has actually taken it.

## A real example: nested oracles in a security pipeline

Open Library's agent factory uses Oracle in layers. A security lead agent owns
the process; each individual advisory is worked by its own agent, and *each
has its own oracle*.

A code review raises a possible vulnerability. If it warrants one, a private
security advisory is opened, which automatically triggers a fix pipeline. The
agent that owns that advisory follows an oracle whose every state is a
verifiable artifact, not a judgment call:

1. **Triage** -- is this a real, reachable vulnerability of consequence? If
   not, get a second opinion from the lead and dismiss it *with a database
   record*, so the same claim can't reopen as a duplicate later.
2. **Proof** -- an actual reproduction demonstrated in Docker, not merely a
   passing test suite.
3. **Fix** -- a private draft PR, tested end-to-end to close the repro.
4. **Review** -- passed an independent subagent's adversarial review; if that
   forced changes, the oracle sends it back to *Fix*.
5. **Handoff** -- rebased, conflict-checked, taken out of draft, and the lead
   notified it's ready.

Only once every one of those checks passes is the PR surfaced to a human. The
lead runs its *own* oracle on top -- spinning up the per-advisory agents,
polling their status, relaying the next required action to the human,
requesting changes, and cleaning up.

Two things this shows that a flat checklist can't. The states are checked
against reality every time: *Proof* isn't done because the agent says so, it's
done because a repro exists. And the machines *nest* -- a lead oracle
coordinating a fleet of per-unit oracles, each the single source of truth for
"where is this one, and what's next."

## Develop

```bash
pip install -e ".[dev]"
pytest tests/
```
