"""run_plan tool tests."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from cascade_mcp.config import load_config
from cascade_mcp.tools.run_plan import _topo_waves, run_plan


class TestTopoWaves:
    """Test the Kahn's algorithm implementation."""

    def test_topo_waves_orders_by_deps(self):
        """3-spec chain: a <- b <- c."""
        deps = {
            "a": set(),
            "b": {"a"},
            "c": {"b"},
        }
        result = _topo_waves(deps)
        assert result == [["a"], ["b"], ["c"]]

    def test_topo_waves_single_wave_when_independent(self):
        """Independent specs run in a single wave."""
        deps = {
            "a": set(),
            "b": set(),
            "c": set(),
        }
        result = _topo_waves(deps)
        assert result == [["a", "b", "c"]]

    def test_topo_waves_complex_dependencies(self):
        """Diamond: a <- b,c; b,c <- d."""
        deps = {
            "a": set(),
            "b": {"a"},
            "c": {"a"},
            "d": {"b", "c"},
        }
        result = _topo_waves(deps)
        assert result == [["a"], ["b", "c"], ["d"]]

    def test_topo_waves_raises_on_cycle(self):
        """Cycle detection."""
        deps = {
            "a": {"b"},
            "b": {"a"},
        }
        with pytest.raises(ValueError, match="dependency cycle"):
            _topo_waves(deps)

    def test_topo_waves_raises_on_self_cycle(self):
        """Self-cycle detection."""
        deps = {
            "a": {"a"},
        }
        with pytest.raises(ValueError, match="dependency cycle"):
            _topo_waves(deps)

    def test_topo_waves_partial_cycle(self):
        """Cycle in a subset of specs."""
        deps = {
            "a": set(),
            "b": {"c"},
            "c": {"b"},
        }
        with pytest.raises(ValueError, match="dependency cycle"):
            _topo_waves(deps)


class TestRunPlan:
    """Test the run_plan orchestrator."""

    def test_run_plan_errors_when_no_plan(self, tmp_path: Path):
        """Error when .cascade/plan.md doesn't exist."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / ".git").mkdir()

        cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")

        result = asyncio.run(
            run_plan(
                conventions_path=None,
                config=cfg,
                repo_root=repo,
                timeout=5,
            )
        )
        assert not result["ok"]
        assert "no plan.md found" in result["error"]

    def test_run_plan_errors_when_no_specs(self, tmp_path: Path):
        """Error when .cascade/specs/ is empty."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / ".git").mkdir()
        (repo / ".cascade" / "specs").mkdir(parents=True)
        (repo / ".cascade" / "plan.md").write_text("# Plan\n")

        cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")

        result = asyncio.run(
            run_plan(
                conventions_path=None,
                config=cfg,
                repo_root=repo,
                timeout=5,
            )
        )
        assert not result["ok"]
        assert "no specs found" in result["error"]

    def test_run_plan_parses_depends_on_frontmatter(self, tmp_path: Path):
        """Verify that depends_on is extracted from spec frontmatter."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / ".git").mkdir()
        specs_dir = repo / ".cascade" / "specs"
        specs_dir.mkdir(parents=True)

        # Write plan
        (repo / ".cascade" / "plan.md").write_text("# Plan\n")

        # Write specs with depends_on
        (specs_dir / "01-first.md").write_text(
            "---\ntask: 01-first\nstatus: ready\n---\n# Task"
        )
        (specs_dir / "02-second.md").write_text(
            "---\ntask: 02-second\ndepends_on: ['01-first']\nstatus: ready\n---\n# Task"
        )

        cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
        cfg = cfg.with_overrides(preset="cheap")  # Use cheap preset to avoid real models

        # Patch run_plan's own binding (it did `from ... import implement_parallel`).
        from cascade_mcp.tools import run_plan as run_plan_module

        original_implement = run_plan_module.implement_parallel
        calls = []

        async def mock_implement(**kwargs):
            calls.append(kwargs)
            return {
                "ok": True,
                "completed": kwargs.get("spec_paths", []),
                "handovers": [],
                "crashed": [],
                "results": [],
                "resolved": 0,
            }

        run_plan_module.implement_parallel = mock_implement

        try:
            result = asyncio.run(
                run_plan(
                    conventions_path=None,
                    config=cfg,
                    repo_root=repo,
                    timeout=5,
                )
            )
            # Should have 2 waves: first [01-first], then [02-second]
            assert len(calls) == 2
            assert len(calls[0]["spec_paths"]) == 1  # 01-first
            assert len(calls[1]["spec_paths"]) == 1  # 02-second
        finally:
            run_plan_module.implement_parallel = original_implement

    def test_run_plan_stops_on_crashed_wave(self, tmp_path: Path):
        """Stop processing when a wave crashes."""
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / ".git").mkdir()
        specs_dir = repo / ".cascade" / "specs"
        specs_dir.mkdir(parents=True)

        # Write plan
        (repo / ".cascade" / "plan.md").write_text("# Plan\n")

        # Write specs: 01 and 02 are independent, 03 depends on 02
        (specs_dir / "01-a.md").write_text("---\ntask: 01-a\nstatus: ready\n---\n# Task")
        (specs_dir / "02-b.md").write_text("---\ntask: 02-b\nstatus: ready\n---\n# Task")
        (specs_dir / "03-c.md").write_text(
            "---\ntask: 03-c\ndepends_on: ['02-b']\nstatus: ready\n---\n# Task"
        )

        cfg = load_config(env={}, yaml_path=tmp_path / "noconfig.yaml")
        cfg = cfg.with_overrides(preset="cheap")

        from cascade_mcp.tools import run_plan as run_plan_module

        original_implement = run_plan_module.implement_parallel
        calls = []

        async def mock_implement(**kwargs):
            calls.append(kwargs)
            # First wave (01, 02) succeeds; second wave (03) crashes
            if len(calls) == 1:
                return {
                    "ok": True,
                    "completed": kwargs.get("spec_paths", []),
                    "handovers": [],
                    "crashed": [],
                    "results": [],
                    "resolved": 0,
                }
            else:
                # Second wave crashes
                return {
                    "ok": False,
                    "completed": [],
                    "handovers": [],
                    "crashed": kwargs.get("spec_paths", []),
                    "results": [],
                    "resolved": 0,
                }

        run_plan_module.implement_parallel = mock_implement

        try:
            result = asyncio.run(
                run_plan(
                    conventions_path=None,
                    config=cfg,
                    repo_root=repo,
                    timeout=5,
                )
            )
            # Only 2 calls (2 waves): first with [01-a, 02-b], second with [03-c]
            assert len(calls) == 2
            assert not result["ok"]  # Overall failed due to crash
            assert len(result["crashed"]) > 0
        finally:
            run_plan_module.implement_parallel = original_implement
