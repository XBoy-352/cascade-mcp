"""Plan tool integration test using a fake `claude` binary.

The fake binary writes plan.md and specs/01-*.md into the cwd, mimicking
what a real planner would produce. We verify the wrapper picks up the
artifacts and shapes the right return payload.
"""

from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

from cascade_mcp.config import load_config
from cascade_mcp.tools.plan import plan as plan_tool


def _make_fake_planner(bindir: Path) -> None:
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / "claude"
    # Fake planner: write plan.md and one spec, then echo JSON result.
    script.write_text(
        "#!/usr/bin/env bash\n"
        "cat > /dev/null\n"  # drain stdin
        'mkdir -p .cascade/specs\n'
        'echo "# Plan: fake" > .cascade/plan.md\n'
        'echo "# Task 01\\nfake spec" > .cascade/specs/01-thing.md\n'
        'echo \'{"result": "Wrote 1 spec to .cascade/specs/."}\'\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def test_plan_tool_writes_artifacts(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()  # mark as repo root

    bindir = tmp_path / "bin"
    _make_fake_planner(bindir)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        plan_tool(
            brief="build a thing",
            context_paths=["pkg/foo"],
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )

    assert result["ok"] is True
    assert result["plan_path"] == ".cascade/plan.md"
    assert result["specs"] == [".cascade/specs/01-thing.md"]
    assert result["model"] == cfg.planner
    assert "Wrote 1 spec" in result["summary"]
    assert (repo / ".cascade" / "plan.md").read_text().startswith("# Plan: fake")


def test_plan_tool_records_run(tmp_path: Path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()

    bindir = tmp_path / "bin"
    _make_fake_planner(bindir)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    asyncio.run(
        plan_tool(brief="x", context_paths=None, config=cfg, repo_root=repo, timeout=10)
    )

    runs_dir = repo / ".cascade" / "runs"
    runs = list(runs_dir.glob("*.json"))
    assert len(runs) == 1
    assert "plan" in runs[0].name


def test_plan_tool_failure_when_no_plan_written(tmp_path: Path, monkeypatch):
    """If the planner exits 0 but doesn't write plan.md, ok=False."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()

    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "claude"
    script.write_text(
        "#!/usr/bin/env bash\n"
        "cat > /dev/null\n"
        'echo \'{"result": "I did nothing"}\'\n'
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        plan_tool(brief="x", context_paths=None, config=cfg, repo_root=repo, timeout=10)
    )
    assert result["ok"] is False
    assert result["plan_path"] is None
    assert result["specs"] == []
