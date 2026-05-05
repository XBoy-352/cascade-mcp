"""Subprocess wrapper tests.

These mock out `claude` by setting PATH to a stub script that prints a
fixed JSON payload. We don't want unit tests to spawn the real CLI.
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path

import pytest

from cascade_mcp.subprocess_wrapper import run_claude_subprocess


def _make_fake_claude(bindir: Path, body: dict, exit_code: int = 0) -> None:
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / "claude"
    payload = json.dumps(body).replace("'", "'\\''")
    script.write_text(
        "#!/usr/bin/env bash\n"
        # Drain stdin so the parent's communicate() does not block.
        "cat > /dev/null\n"
        f"echo '{payload}'\n"
        f"exit {exit_code}\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch):
    bindir = tmp_path / "bin"
    _make_fake_claude(bindir, {"result": "hello from fake claude"})
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    return bindir


def test_subprocess_success(fake_claude, tmp_path: Path):
    cwd = tmp_path / "work"
    result = asyncio.run(
        run_claude_subprocess(
            prompt="say hi",
            model="haiku",
            cwd=cwd,
            allowed_tools=["Read"],
            timeout=10,
        )
    )
    assert result.ok
    assert result.returncode == 0
    assert result.parsed == {"result": "hello from fake claude"}
    assert result.text == "hello from fake claude"
    assert "--model" in result.cmd and "haiku" in result.cmd
    assert "--allowedTools" in result.cmd


def test_subprocess_non_json_stdout(tmp_path: Path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "claude"
    script.write_text("#!/usr/bin/env bash\ncat > /dev/null\necho not-json\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    result = asyncio.run(
        run_claude_subprocess(prompt="x", model="haiku", cwd=tmp_path / "w", timeout=10)
    )
    assert result.ok
    assert result.parsed is None
    # Falls back to raw stdout.
    assert "not-json" in result.text


def test_subprocess_nonzero_exit(tmp_path: Path, monkeypatch):
    bindir = tmp_path / "bin"
    _make_fake_claude(bindir, {"result": "boom"}, exit_code=2)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    result = asyncio.run(
        run_claude_subprocess(prompt="x", model="haiku", cwd=tmp_path / "w", timeout=10)
    )
    assert not result.ok
    assert result.returncode == 2


def test_subprocess_timeout(tmp_path: Path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "claude"
    script.write_text("#!/usr/bin/env bash\ncat > /dev/null\nsleep 30\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")

    result = asyncio.run(
        run_claude_subprocess(prompt="x", model="haiku", cwd=tmp_path / "w", timeout=1)
    )
    assert not result.ok
    assert result.returncode == -1
    assert "timeout" in result.stderr
