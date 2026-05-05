"""escalate tool tests with a fake `claude` binary."""

from __future__ import annotations

import asyncio
import os
import stat
from pathlib import Path

from cascade_mcp.config import load_config
from cascade_mcp.tools.escalate import escalate


def _make_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / ".cascade" / "specs").mkdir(parents=True)
    (repo / ".cascade" / "handovers").mkdir(parents=True)
    return repo


def _write_handover(repo: Path, num: int, name: str) -> Path:
    p = repo / ".cascade" / "handovers" / f"{num:02d}-{name}.md"
    p.write_text(
        "---\n"
        f"status: stuck\ntier: haiku\ntask: {num:02d}-{name}\n"
        "---\n"
        f"# Task {num}: {name}\n\n## Status\nStuck — fake reason\n"
        "## What I ruled out\n- option A — no good\n"
    )
    return p


def _write_spec(repo: Path, num: int, name: str) -> Path:
    p = repo / ".cascade" / "specs" / f"{num:02d}-{name}.md"
    p.write_text(f"# Spec {num}: {name}\nfake spec body\n")
    return p


def _make_fake_claude(bindir: Path, mode: str, handover_abs: Path) -> None:
    """`mode` is 'resolve' or 'stay-stuck'."""
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / "claude"
    if mode == "resolve":
        body = (
            "#!/usr/bin/env bash\n"
            "cat > /dev/null\n"
            f'cat >> "{handover_abs}" <<EOF\n'
            "\n## Sonnet escalation (resolved)\n\n"
            "fake escalator fixed it.\n"
            "EOF\n"
            'echo \'{"result": "Resolved task."}\'\n'
        )
    elif mode == "stay-stuck":
        body = (
            "#!/usr/bin/env bash\n"
            "cat > /dev/null\n"
            f'cat >> "{handover_abs}" <<EOF\n'
            "\n## Sonnet escalation (stuck)\n\n"
            "still no idea.\n"
            "EOF\n"
            'echo \'{"result": "Still stuck."}\'\n'
        )
    elif mode == "noop":
        body = (
            "#!/usr/bin/env bash\n"
            "cat > /dev/null\n"
            'echo \'{"result": "did nothing"}\'\n'
        )
    else:
        raise ValueError(mode)
    script.write_text(body)
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def test_escalator_resolves(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path)
    h = _write_handover(repo, 2, "auth")
    _write_spec(repo, 2, "auth")

    _make_fake_claude(tmp_path / "bin", "resolve", h)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        escalate(
            handover_path=str(h),
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )

    assert result["status"] == "resolved"
    assert "(resolved)" in h.read_text()


def test_escalator_stays_stuck(tmp_path: Path, monkeypatch):
    repo = _make_repo(tmp_path)
    h = _write_handover(repo, 3, "rate-limit")
    _write_spec(repo, 3, "rate-limit")

    _make_fake_claude(tmp_path / "bin", "stay-stuck", h)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        escalate(
            handover_path=str(h),
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )

    assert result["status"] == "stuck"
    text = h.read_text()
    assert "(stuck)" in text


def test_escalator_noop_treated_as_stuck(tmp_path: Path, monkeypatch):
    """A clean-exit subprocess that didn't append must not be 'resolved'."""
    repo = _make_repo(tmp_path)
    h = _write_handover(repo, 4, "thing")
    _write_spec(repo, 4, "thing")

    _make_fake_claude(tmp_path / "bin", "noop", h)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        escalate(
            handover_path=str(h),
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )
    assert result["status"] == "stuck"


def test_missing_handover_is_error(tmp_path: Path):
    repo = _make_repo(tmp_path)
    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        escalate(
            handover_path=".cascade/handovers/99-missing.md",
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )
    assert result["status"] == "error"


def test_runs_without_companion_spec(tmp_path: Path, monkeypatch):
    """If specs/NN-name.md doesn't exist, escalate still runs (just without spec context)."""
    repo = _make_repo(tmp_path)
    h = _write_handover(repo, 5, "orphan")
    # Note: no spec.

    _make_fake_claude(tmp_path / "bin", "resolve", h)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")

    cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
    result = asyncio.run(
        escalate(
            handover_path=str(h),
            config=cfg,
            repo_root=repo,
            timeout=10,
        )
    )
    assert result["status"] == "resolved"
