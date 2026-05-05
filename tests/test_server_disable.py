"""Tests for the CASCADE_DISABLED / CASCADE_DISABLE_WORKERS gates.

We call the underlying tool functions through the same code path the
MCP tool handlers use, by reaching into server._config() via env vars.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from cascade_mcp import server
from cascade_mcp.config import load_config


def test_status_reports_config(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(server, "_config", lambda: load_config(env={}, yaml_path=tmp_path / "x"))
    out = server.status()
    assert out["preset"] == "opus_haiku"
    assert out["planner"] == "opus"
    assert out["disabled"] is False
    assert out["disabled_workers"] is False
    assert out["recent_runs"] == []


def test_disabled_flag_blocks_plan(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        server,
        "_config",
        lambda: load_config(env={"CASCADE_DISABLED": "1"}, yaml_path=tmp_path / "x"),
    )
    result = asyncio.run(server.plan(brief="x"))
    assert result["ok"] is False
    assert "disabled" in result["error"]


def test_disabled_flag_blocks_implement(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        server,
        "_config",
        lambda: load_config(env={"CASCADE_DISABLED": "1"}, yaml_path=tmp_path / "x"),
    )
    result = asyncio.run(server.implement_parallel(spec_paths=["x"]))
    assert result["ok"] is False
    assert "disabled" in result["error"]


def test_disable_workers_blocks_implement_only(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        server,
        "_config",
        lambda: load_config(
            env={"CASCADE_DISABLE_WORKERS": "1"}, yaml_path=tmp_path / "x"
        ),
    )
    result = asyncio.run(server.implement_parallel(spec_paths=["x"]))
    assert result["ok"] is False
    assert "workers disabled" in result["error"]


def test_disabled_flag_blocks_escalate(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        server,
        "_config",
        lambda: load_config(env={"CASCADE_DISABLED": "1"}, yaml_path=tmp_path / "x"),
    )
    result = asyncio.run(server.escalate(handover_path="x"))
    assert result["status"] == "error"
    assert "disabled" in result["details"]


def test_disabled_flag_blocks_review(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        server,
        "_config",
        lambda: load_config(env={"CASCADE_DISABLED": "1"}, yaml_path=tmp_path / "x"),
    )
    result = asyncio.run(server.review())
    assert result["ok"] is False
    assert "disabled" in result["error"]
