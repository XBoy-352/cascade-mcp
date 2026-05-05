"""End-to-end smoke test using a fake `claude` binary.

Walks through plan → implement_parallel → escalate → review on a
made-up brief (a tiny utils module). The fake binary inspects the
prompt to decide what artifacts to produce, so we exercise the real
orchestration logic without spawning any real models.
"""

from __future__ import annotations

import asyncio
import os
import stat
import subprocess
from pathlib import Path

from cascade_mcp.config import load_config
from cascade_mcp.tools.escalate import escalate
from cascade_mcp.tools.implement import implement_parallel
from cascade_mcp.tools.plan import plan
from cascade_mcp.tools.review import review

# A single fake `claude` binary that branches on the user message. The
# planner sees "# Brief", the implementer sees "# Spec:", the escalator
# sees "# Handover:", the reviewer sees "# Plan:" + "# Diff".
FAKE_CLAUDE = r"""#!/usr/bin/env bash
set -e
PROMPT="$(cat)"
REPO_ROOT="__REPO_ROOT__"

# 1) Planner: Brief present, no Spec/Handover/Diff.
if [[ $PROMPT == *"# Brief"* && $PROMPT != *"# Spec:"* && $PROMPT != *"# Handover:"* ]]; then
  mkdir -p "$REPO_ROOT/.cascade/specs"
  cat > "$REPO_ROOT/.cascade/plan.md" <<EOF
# Plan: utils module

## Overview
Three small functions: add, multiply, divide. Each gets a test.

## Task list
01. add — pure function
02. multiply — pure function
03. divide — pure function with zero check

## Dependency graph
all independent.
EOF
  for n in 01 02 03; do
    case $n in
      01) op=add; sym=+ ;;
      02) op=multiply; sym=* ;;
      03) op=divide; sym=/ ;;
    esac
    cat > "$REPO_ROOT/.cascade/specs/${n}-${op}.md" <<EOF
---
task: ${n}-${op}
status: ready
---

# Task ${n}: ${op}

## Goal
Implement \`${op}(a, b)\` returning \`a ${sym} b\`.

## Interface
\`def ${op}(a: int, b: int) -> int\`

## Pattern
N/A.

## Acceptance
File \`utils.py\` exposes \`${op}\`.
EOF
  done
  echo '{"result": "Wrote 3 specs.", "usage": {"inputTokens": 500, "outputTokens": 200, "cacheCreationTokens": 0, "cacheReadTokens": 0}}'
  exit 0
fi

# 2) Implementer: Spec present.
if [[ $PROMPT == *"# Spec:"* ]]; then
  # Extract spec slug from the path "01-add.md".
  [[ $PROMPT =~ \#\ Spec:\ \.cascade/specs/([0-9]{2})-([a-z]+)\.md ]]
  NUM="${BASH_REMATCH[1]}"
  OP="${BASH_REMATCH[2]}"
  case $OP in
    add) BODY="def add(a, b): return a + b" ;;
    multiply) BODY="def multiply(a, b): return a * b" ;;
    # Divide intentionally fails: it raises something but the spec is ambiguous on zero.
    # We simulate by writing a handover instead of code.
    divide)
      [[ $PROMPT =~ handover\ doc\ to\ \`([^\`]+)\` ]]
      cat > "$REPO_ROOT/${BASH_REMATCH[1]}" <<EOF
---
status: stuck
tier: haiku
task: 03-divide
---

# Task 03: divide

## Status
Stuck — spec didn't say what to do for b=0.

## What I tried
- Implemented basic division.
- Considered raising ZeroDivisionError vs returning None.

## What I ruled out
- Returning None — Python's int type discipline rejects it.

## Question for senior
Raise on b=0 or pass through?
EOF
      echo '{"result": "Handover written."}'
      exit 0
      ;;
  esac
  # Append to utils.py atomically. Workers run in parallel; macOS lacks
  # flock(1), so use mkdir(2) as a busy-wait mutex.
  while ! mkdir "$REPO_ROOT/utils.py.lock" 2>/dev/null; do sleep 0.05; done
  touch "$REPO_ROOT/utils.py"
  echo "$BODY" >> "$REPO_ROOT/utils.py"
  rmdir "$REPO_ROOT/utils.py.lock"
  echo '{"result": "Wrote function.", "usage": {"inputTokens": 300, "outputTokens": 100, "cacheCreationTokens": 0, "cacheReadTokens": 0}}'
  exit 0
fi

# 3) Escalator: Handover present.
if [[ $PROMPT == *"# Handover:"* ]]; then
  [[ $PROMPT =~ \#\ Handover:\ ([^[:space:]]+) ]]
  HANDOVER_REL="${BASH_REMATCH[1]}"
  HANDOVER="$REPO_ROOT/$HANDOVER_REL"
  # Append the resolution to utils.py.
  while ! mkdir "$REPO_ROOT/utils.py.lock" 2>/dev/null; do sleep 0.05; done
  echo "def divide(a, b): return a // b if b else 0" >> "$REPO_ROOT/utils.py"
  rmdir "$REPO_ROOT/utils.py.lock"
  cat >> "$HANDOVER" <<EOF

## Sonnet escalation (resolved)

Spec was ambiguous; chose b=0 → 0 to avoid raising. Implementation appended.
EOF
  echo '{"result": "Resolved task.", "usage": {"inputTokens": 400, "outputTokens": 150, "cacheCreationTokens": 0, "cacheReadTokens": 0}}'
  exit 0
fi

# 4) Reviewer: Diff present.
if [[ $PROMPT == *"# Diff"* ]]; then
  cat > "$REPO_ROOT/.cascade/review.md" <<EOF
# Review

## Summary
Three functions implemented; divide chose b=0 → 0 per escalator note.

## Issues

- **minor** \`utils.py\` — add docstrings.

## OK / not flagged
- add, multiply implementations match specs.
EOF
  echo '{"result": "Wrote review.", "usage": {"inputTokens": 400, "outputTokens": 150, "cacheCreationTokens": 0, "cacheReadTokens": 0}}'
  exit 0
fi

echo '{"result": "fake claude default", "usage": {"inputTokens": 100, "outputTokens": 50, "cacheCreationTokens": 0, "cacheReadTokens": 0}}'
"""


def _make_fake_claude(bindir: Path, repo: Path) -> None:
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / "claude"
    script.write_text(FAKE_CLAUDE.replace("__REPO_ROOT__", str(repo)))
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def test_smoke_end_to_end(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    # Initial commit so `git diff HEAD` works.
    (repo / "README.md").write_text("# repo\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=repo, check=True)

    bindir = tmp_path / "bin"
    _make_fake_claude(bindir, repo)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")

    # 1. Plan
    plan_result = asyncio.run(
        plan(
            brief="Build a utils module with add, multiply, divide",
            context_paths=None,
            config=cfg,
            repo_root=repo,
            timeout=15,
        )
    )
    assert plan_result["ok"], plan_result
    assert len(plan_result["specs"]) == 3

    # 2. Implement in parallel
    impl_result = asyncio.run(
        implement_parallel(
            spec_paths=plan_result["specs"],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=15,
        )
    )
    # Two should complete; divide hands over.
    assert len(impl_result["completed"]) == 2
    assert len(impl_result["handovers"]) == 1
    assert impl_result["crashed"] == []

    # 3. Escalate the one stuck task
    handover_path = impl_result["handovers"][0]
    esc_result = asyncio.run(
        escalate(
            handover_path=handover_path,
            config=cfg,
            repo_root=repo,
            timeout=15,
        )
    )
    assert esc_result["status"] == "resolved", esc_result

    # All three functions made it into utils.py.
    utils_text = (repo / "utils.py").read_text()
    assert "def add" in utils_text
    assert "def multiply" in utils_text
    assert "def divide" in utils_text

    # 4. Review (after staging so untracked files show up in `git diff HEAD`)
    subprocess.run(["git", "add", "-N", "utils.py"], cwd=repo, check=True)
    rev_result = asyncio.run(
        review(diff_range="HEAD", config=cfg, repo_root=repo, timeout=15)
    )
    assert rev_result["ok"], rev_result
    assert rev_result["review_path"] == ".cascade/review.md"
    assert "## Summary" in (repo / ".cascade" / "review.md").read_text()


def test_status_returns_cumulative_cost(tmp_path: Path):
    """Verify that status() aggregates cost from recent runs."""
    import json
    from cascade_mcp import artifacts, server

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()

    dirs = artifacts.init_cascade_dir(repo)

    # Write a fake run with cost data
    cost_entry = {
        "tier": "worker",
        "model": "claude-haiku-4-5",
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_creation_tokens": 0,
        "cache_read_tokens": 0,
        "cost_usd": 0.001,
    }
    fake_run = {
        "kind": "implement",
        "ts": 1234567890,
        "completed": [".cascade/specs/01-thing.md"],
        "handovers": [],
        "crashed": [],
        "model": "claude-haiku-4-5",
        "cost": {
            "actual_usd": 0.001,
            "vs_all_sonnet_usd": 0.003,
            "vs_all_opus_usd": 0.005,
            "tiers": [cost_entry],
        },
    }

    # Write the fake run file
    run_file = dirs.runs / "1234567890-implement.json"
    run_file.write_text(json.dumps(fake_run, indent=2))

    # Call status() by invoking it directly (not via MCP)
    from cascade_mcp.config import load_config

    # Patch _config, _repo_root to return our test values
    original_config = server._config
    original_repo_root = server._repo_root

    try:
        server._config = lambda: load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
        server._repo_root = lambda: repo

        result = server.status()

        assert "cumulative_cost" in result
        assert result["cumulative_cost"]["actual_usd"] > 0
        assert "tiers" in result["cumulative_cost"]
        assert len(result["cumulative_cost"]["tiers"]) > 0
    finally:
        server._config = original_config
        server._repo_root = original_repo_root
