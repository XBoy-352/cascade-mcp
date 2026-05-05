"""implement_parallel tests with a fake `claude` binary.

We dispatch the fake based on the prompt content (read from stdin) so
one binary can simulate success, handover, and crash for different
specs in the same test.
"""

from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

from cascade_mcp.config import load_config
from cascade_mcp.tools.implement import implement_parallel


FAKE_CLAUDE = r"""#!/usr/bin/env bash
# Read the user message from stdin and route based on which spec it is.
# The orchestrator inlines the spec body, so we grep for a marker.
PROMPT="$(cat)"

# Find handover path: it appears after "handover doc to `". Use bash regex.
[[ $PROMPT =~ handover\ doc\ to\ \`([^\`]+)\` ]]
HANDOVER="${BASH_REMATCH[1]}"

# Detect if this is an escalator invocation (handover in prompt content).
if [[ $PROMPT == *"# Handover:"* ]]; then
  # Escalator prompt uses "# Handover: path" format — extract the path from that line.
  HANDOVER=$(echo "$PROMPT" | grep "^# Handover:" | head -1 | sed 's/^# Handover: //' | tr -d '\r')
  REPO_ROOT="$ADD_DIR_HACK"  # tests pass repo root via env
  cat >> "$REPO_ROOT/$HANDOVER" <<'EOF'

## Sonnet escalation (resolved)

Resolved the issue.
EOF
  echo '{"result": "Escalation resolved.", "usage": {"inputTokens": 100, "outputTokens": 50, "cacheCreationTokens": 0, "cacheReadTokens": 0}}'
  exit 0
fi

# Find which spec by looking for the FAKE-MARKER lines inserted by tests.
if [[ $PROMPT == *FAKE-MARKER:success* ]]; then
  # Worker writes a file in scratch (cwd) and reports success.
  echo "ok" > completed.txt
  echo '{"result": "All checks passed.", "usage": {"inputTokens": 100, "outputTokens": 50, "cacheCreationTokens": 0, "cacheReadTokens": 0}}'
  exit 0
fi

if [[ $PROMPT == *FAKE-MARKER:handover* ]]; then
  # Worker writes a handover doc at the absolute path the orchestrator gave it.
  REPO_ROOT="$ADD_DIR_HACK"  # tests pass repo root via env
  cat > "$REPO_ROOT/$HANDOVER" <<EOF
---
status: stuck
tier: haiku
task: from-fake
---

# stuck on something

## What I tried
- thing 1
EOF
  echo '{"result": "Handover written.", "usage": {"inputTokens": 100, "outputTokens": 50, "cacheCreationTokens": 0, "cacheReadTokens": 0}}'
  exit 0
fi

if [[ $PROMPT == *FAKE-MARKER:crash* ]]; then
  echo '{"result": "boom", "usage": {"inputTokens": 100, "outputTokens": 50, "cacheCreationTokens": 0, "cacheReadTokens": 0}}' >&2
  exit 7
fi

echo '{"result": "default-success", "usage": {"inputTokens": 100, "outputTokens": 50, "cacheCreationTokens": 0, "cacheReadTokens": 0}}'
exit 0
"""


def _make_fake_claude(bindir: Path, repo_root: Path) -> None:
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / "claude"
    # Inject ADD_DIR_HACK so the fake knows where to write the handover.
    script.write_text(
        FAKE_CLAUDE.replace('"$ADD_DIR_HACK"', f'"{repo_root}"')
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / ".cascade" / "specs").mkdir(parents=True)
    return repo


def _write_spec(repo: Path, prefix: str, name: str, marker: str) -> Path:
    p = repo / ".cascade" / "specs" / f"{prefix}-{name}.md"
    p.write_text(f"# Task {prefix}: {name}\nFAKE-MARKER:{marker}\n")
    return p


def test_all_workers_succeed(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path)
    s1 = _write_spec(repo, "01", "thing-a", "success")
    s2 = _write_spec(repo, "02", "thing-b", "success")

    _make_fake_claude(tmp_path / "bin", repo)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        implement_parallel(
            spec_paths=[str(s1), str(s2)],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )

    assert result["ok"] is True
    assert len(result["completed"]) == 2
    assert result["handovers"] == []
    assert result["crashed"] == []
    # Per-worker scratch isolation:
    assert (repo / ".cascade" / "work" / "01" / "completed.txt").exists()
    assert (repo / ".cascade" / "work" / "02" / "completed.txt").exists()


def test_worker_writes_handover(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path)
    s1 = _write_spec(repo, "01", "thing-a", "success")
    s2 = _write_spec(repo, "02", "thing-b", "handover")

    _make_fake_claude(tmp_path / "bin", repo)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        implement_parallel(
            spec_paths=[str(s1), str(s2)],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )

    assert result["ok"] is True  # handovers are not failures
    assert len(result["completed"]) == 1
    assert result["handovers"] == [".cascade/handovers/02-thing-b.md"]
    assert (repo / ".cascade" / "handovers" / "02-thing-b.md").exists()


def test_worker_crash_marks_not_ok(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path)
    s1 = _write_spec(repo, "01", "thing-a", "crash")

    _make_fake_claude(tmp_path / "bin", repo)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        implement_parallel(
            spec_paths=[str(s1)],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )

    assert result["ok"] is False
    assert result["crashed"] == [".cascade/specs/01-thing-a.md"]


def test_empty_spec_list_is_caller_error(tmp_path: Path):
    repo = _make_repo(tmp_path)
    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        implement_parallel(
            spec_paths=[],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )
    assert result["ok"] is False
    assert "no specs" in result["error"]


def test_missing_spec_path_is_caller_error(tmp_path: Path):
    repo = _make_repo(tmp_path)
    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        implement_parallel(
            spec_paths=[".cascade/specs/99-nope.md"],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )
    assert result["ok"] is False
    assert "spec not found" in result["error"]


def test_parallelism_capped_by_config(tmp_path: Path, monkeypatch):
    """Three specs, max_parallel=2 — at most 2 ever run concurrently."""
    repo = _make_repo(tmp_path)
    specs = [_write_spec(repo, f"{i:02d}", f"thing-{i}", "success") for i in (1, 2, 3)]

    bindir = tmp_path / "bin"
    bindir.mkdir()
    counter = repo / "counter"
    counter.write_text("0")
    high = repo / "high"
    high.write_text("0")

    # Concurrency probe: increment counter on entry, snapshot the max,
    # decrement on exit. Use flock for atomicity.
    script = bindir / "claude"
    script.write_text(
        f"""#!/usr/bin/env bash
cat > /dev/null
LOCK="{counter}.lock"
while ! mkdir "$LOCK" 2>/dev/null; do sleep 0.02; done
c=$(cat "{counter}")
c=$((c+1))
echo $c > "{counter}"
h=$(cat "{high}")
if [ $c -gt $h ]; then echo $c > "{high}"; fi
rmdir "$LOCK"
sleep 0.3
while ! mkdir "$LOCK" 2>/dev/null; do sleep 0.02; done
c=$(cat "{counter}")
echo $((c-1)) > "{counter}"
rmdir "$LOCK"
echo '{{"result": "ok"}}'
"""
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    # Force max_parallel=2 via env.
    cfg = load_config(env={"CASCADE_MAX_PARALLEL": "2"}, yaml_path=tmp_path / "noconfig.yaml")
    asyncio.run(
        implement_parallel(
            spec_paths=[str(s) for s in specs],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=15,
        )
    )

    high_water = int(high.read_text().strip())
    assert high_water <= 2, f"expected at most 2 concurrent workers, saw {high_water}"


def test_letter_suffix_spec_routes_to_prefixed_workdir(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path)
    s1 = _write_spec(repo, "03a", "foo", "success")

    _make_fake_claude(tmp_path / "bin", repo)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        implement_parallel(
            spec_paths=[str(s1)],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )

    assert result["ok"] is True
    # Verify that the scratch dir is named after the full prefix, including the letter suffix
    assert (repo / ".cascade" / "work" / "03a" / "completed.txt").exists()


def test_auto_escalate_resolves_handover(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path)
    s1 = _write_spec(repo, "01", "thing-a", "success")
    s2 = _write_spec(repo, "02", "thing-b", "handover")

    _make_fake_claude(tmp_path / "bin", repo)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        implement_parallel(
            spec_paths=[str(s1), str(s2)],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=10,
            auto_escalate=True,
        )
    )

    assert result["ok"] is True
    assert len(result["completed"]) == 2  # Both specs now completed
    assert ".cascade/specs/01-thing-a.md" in result["completed"]
    assert ".cascade/specs/02-thing-b.md" in result["completed"]
    assert result["handovers"] == []  # No more handovers
    assert result["resolved"] == 1  # One spec was escalated and resolved


def test_implement_payload_has_cost(tmp_path: Path, monkeypatch):
    """Verify that implement_parallel returns cost metrics in the payload."""
    repo = _make_repo(tmp_path)
    s1 = _write_spec(repo, "01", "thing-a", "success")

    _make_fake_claude(tmp_path / "bin", repo)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        implement_parallel(
            spec_paths=[str(s1)],
            conventions_path=None,
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )

    assert result["ok"] is True
    assert "cost" in result
    assert isinstance(result["cost"], dict)
    assert result["cost"]["actual_usd"] > 0
    assert result["cost"]["vs_all_sonnet_usd"] > 0
    assert "tiers" in result["cost"]
    assert len(result["cost"]["tiers"]) > 0
