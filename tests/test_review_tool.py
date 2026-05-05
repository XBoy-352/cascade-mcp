"""review tool tests."""

from __future__ import annotations

import asyncio
import os
import stat
import subprocess
from pathlib import Path

from cascade_mcp.config import load_config
from cascade_mcp.tools.review import review


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _make_repo_with_diff(tmp_path: Path) -> Path:
    """Real git repo with one committed file and one uncommitted change."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    f = repo / "main.py"
    f.write_text("def hello():\n    return 'hi'\n")
    _git(repo, "add", "main.py")
    _git(repo, "commit", "-q", "-m", "initial")
    f.write_text("def hello():\n    return 'hello'\n")  # uncommitted
    (repo / ".cascade").mkdir()
    (repo / ".cascade" / "plan.md").write_text("# Plan\nrename hi to hello\n")
    return repo


def _make_fake_reviewer(bindir: Path, repo: Path) -> None:
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / "claude"
    review_path = repo / ".cascade" / "review.md"
    script.write_text(
        "#!/usr/bin/env bash\n"
        "cat > /dev/null\n"
        f'cat > "{review_path}" <<EOF\n'
        "# Review\n\n## Summary\nLooks good.\n\n## Issues\n\nNone.\n"
        "EOF\n"
        'echo \'{"result": "Wrote review."}\'\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def test_review_writes_artifact(tmp_path: Path, monkeypatch):
    repo = _make_repo_with_diff(tmp_path)
    _make_fake_reviewer(tmp_path / "bin", repo)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        review(diff_range="HEAD", config=cfg, repo_root=repo, timeout=10)
    )
    assert result["ok"] is True
    assert result["review_path"] == ".cascade/review.md"
    assert "## Summary" in (repo / ".cascade" / "review.md").read_text()


def test_review_errors_when_no_plan(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        review(diff_range="HEAD", config=cfg, repo_root=repo, timeout=10)
    )
    assert result["ok"] is False
    assert "no plan" in result["error"]


def test_review_errors_on_empty_diff(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("hi")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-q", "-m", "x")
    (repo / ".cascade").mkdir()
    (repo / ".cascade" / "plan.md").write_text("# plan\n")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        review(diff_range="HEAD", config=cfg, repo_root=repo, timeout=10)
    )
    assert result["ok"] is False
    assert "empty diff" in result["error"]
