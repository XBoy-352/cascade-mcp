# cascade-mcp

A local MCP server that orchestrates multi-model coding work. The main
Claude Code session stays on one model and dispatches mechanical
execution work to cheaper parallel workers via subprocess calls to
`claude -p`. Failures escalate to higher tiers via handover docs
instead of restarting from scratch.

## Why this exists

On a fixed-quota subscription, Opus consumes weighted-tokens ~5x faster
than Sonnet and ~15x faster than Haiku. Doing all coding work on Opus
burns the weekly quota in a few days. But Opus's reasoning is what
produces good architecture — you don't want to lose that.

The cascade splits the work:

- **Senior model thinks** — produces detailed task specs.
- **Junior models execute** — implement specs mechanically in parallel.
- **Senior model reviews** — catches issues across the integrated output.
- **Failures escalate** — junior failures flow up with context (a
  "handover doc"), so the next tier doesn't restart from zero.

Filesystem (`.cascade/`) is the message bus — no in-memory state crosses
subprocess boundaries.

## Tools

The MCP server exposes:

| Tool | Purpose |
|---|---|
| `cascade.plan` | Decompose a brief into mechanical specs |
| `cascade.implement_parallel` | Run worker subprocesses in parallel |
| `cascade.escalate` | Pick up a stuck handover with a higher tier |
| `cascade.review` | Review the diff against the plan |
| `cascade.status` | Report current config + recent runs |

Each tool accepts optional `preset` and per-tier model overrides.

## Quick start

```bash
git clone <repo>
cd cascade-mcp
uv pip install -e .
claude mcp add cascade -- cascade-mcp-server
```

In any repo, just describe what you want — Claude will reach for the
cascade tools when the workflow fits:

> "Add rate limiting to the moderation API. Use the cascade."

## Configuration

Built-in presets (default: `opus_haiku`):

| Preset | Planner | Worker | Escalator | Reviewer |
|---|---|---|---|---|
| opus_haiku | opus | haiku | sonnet | opus |
| opus_sonnet | opus | sonnet | opus | opus |
| sonnet_haiku | sonnet | haiku | sonnet | sonnet |
| cheap | sonnet | haiku | haiku | sonnet |

Override via `~/.cascade/config.yaml`:

```yaml
preset: opus_haiku
max_parallel: 8

# Optional: define your own preset.
presets:
  my_custom:
    planner: opus
    worker: sonnet
    escalator: opus
    reviewer: sonnet
```

Or via env vars:

- `CASCADE_PRESET=opus_sonnet`
- `CASCADE_PLANNER_MODEL=opus`
- `CASCADE_WORKER_MODEL=haiku`
- `CASCADE_ESCALATOR_MODEL=sonnet`
- `CASCADE_REVIEWER_MODEL=opus`
- `CASCADE_MAX_PARALLEL=8`

## Disable

- `CASCADE_DISABLED=1` — all tools return an error; main session falls
  back to doing the work directly.
- `CASCADE_DISABLE_WORKERS=1` — keeps plan/escalate/review available
  but blocks `implement_parallel`.

## Artifact layout

```
.cascade/
├── plan.md                       # planner output
├── specs/NN-name.md              # one spec per task
├── handovers/NN-name.md          # only created on worker failure
├── review.md                     # reviewer output
├── work/NN/                      # per-worker scratch (gitignored)
└── runs/<ts>-<kind>.json         # run history (gitignored)
```

The `.cascade/.gitignore` is created automatically and ignores `work/`
and `runs/`. Keep the `plan.md` / `specs/` / `handovers/` / `review.md`
checked in if you want the audit trail; ignore them in your repo
`.gitignore` if you don't.

## Handover doc format

When a worker can't complete a task, it writes a handover instead of
guessing. The handover preserves what the lower tier learned so the
higher tier doesn't redo work.

```markdown
---
status: stuck
tier: haiku
task: 02-auth-middleware
---

# Task 02: Auth Middleware

## Status
Stuck — need senior input on AuthValidator interface.

## What I did
Implemented request parsing successfully.

## What I tried
1. Implemented request parsing — works, tests pass.
2. Tried to import AuthValidator — not found.
3. Searched codebase — zero matches.

## What I ruled out
- Not in `pkg/auth/`.
- Not a typo (checked variations).

## Question for senior
Should I create the interface or is it in a package I haven't found?
```

The escalator appends its own section in place. Format details in
`src/cascade_mcp/prompts/`.

## Project layout

```
src/cascade_mcp/
├── server.py                # MCP entry point
├── config.py                # presets + env vars
├── subprocess_wrapper.py    # `claude -p` wrapper
├── artifacts.py             # .cascade/ management
├── tools/
│   ├── plan.py
│   ├── implement.py
│   ├── escalate.py
│   └── review.py
└── prompts/
    ├── planner.md
    ├── implementer.md
    ├── escalator.md
    └── reviewer.md
tests/
├── test_artifacts.py
├── test_config.py
├── test_subprocess.py
├── test_plan_tool.py
├── test_implement_tool.py
├── test_escalate_tool.py
├── test_review_tool.py
├── test_server_disable.py
└── test_smoke.py            # end-to-end with a fake `claude` binary
examples/
└── conventions.md           # template a planner can reference
```

## Tests

```bash
uv run pytest tests/
```

The suite uses fake `claude` binaries on `PATH` to exercise the real
orchestration code without spawning real models.

## ToS notes

- Calls the official `claude` CLI binary as a subprocess via `claude -p`.
- Each user must have their own subscription or API key.
- Does NOT extract OAuth tokens, does NOT impersonate Claude Code.
- Uses MCP, the official extension mechanism.

The architecture is designed to stay within Anthropic's terms by using
only the official subprocess interface.

## License

MIT.
