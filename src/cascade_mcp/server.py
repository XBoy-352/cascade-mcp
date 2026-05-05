"""MCP server entry point.

Registers cascade.* tools with FastMCP and runs over stdio. The main
Claude Code session calls these tools to dispatch work to subprocess
tiers.
"""

from __future__ import annotations

from pathlib import Path

from mcp.server.fastmcp import FastMCP

from cascade_mcp import artifacts
from cascade_mcp.config import Config, load_config
from cascade_mcp.tools import escalate as escalate_tool
from cascade_mcp.tools import implement as implement_tool
from cascade_mcp.tools import plan as plan_tool
from cascade_mcp.tools import review as review_tool

DISABLED_MESSAGE = "cascade disabled — do the work directly"
WORKERS_DISABLED_MESSAGE = "cascade workers disabled — only plan/review available"

mcp = FastMCP("cascade")


def _config() -> Config:
    """Load fresh on each call so env changes mid-session apply.

    YAML is read each time too — cheap enough for the call rates we
    expect, and lets users edit config without restarting.
    """
    return load_config()


def _repo_root() -> Path:
    return artifacts.find_repo_root(Path.cwd())


@mcp.tool()
async def plan(
    brief: str,
    context_paths: list[str] | None = None,
    preset: str | None = None,
    planner: str | None = None,
) -> dict:
    """Decompose a brief into mechanical task specs.

    Args:
        brief: What to build/fix/refactor.
        context_paths: Optional files/dirs the planner should read first.
        preset: Override the configured preset for this call.
        planner: Override the planner model for this call.

    Writes `.cascade/plan.md` and `.cascade/specs/NN-name.md`. Returns a
    summary dict with the spec paths.
    """
    cfg = _config()
    if cfg.disabled:
        return {"ok": False, "error": DISABLED_MESSAGE}
    cfg = cfg.with_overrides(preset=preset, planner=planner)
    return await plan_tool.plan(
        brief=brief,
        context_paths=context_paths,
        config=cfg,
        repo_root=_repo_root(),
    )


@mcp.tool()
async def implement_parallel(
    spec_paths: list[str],
    conventions_path: str | None = None,
    preset: str | None = None,
    worker: str | None = None,
) -> dict:
    """Execute multiple task specs in parallel via worker subprocesses.

    Args:
        spec_paths: List of spec files (e.g. ".cascade/specs/01-name.md").
        conventions_path: Optional path to a project conventions doc.
        preset: Override the configured preset for this call.
        worker: Override the worker model for this call.

    Each spec runs in its own scratch dir and either completes or
    writes a handover doc. Returns classified outcomes.
    """
    cfg = _config()
    if cfg.disabled:
        return {"ok": False, "error": DISABLED_MESSAGE}
    if cfg.disable_workers:
        return {"ok": False, "error": WORKERS_DISABLED_MESSAGE}
    cfg = cfg.with_overrides(preset=preset, worker=worker)
    return await implement_tool.implement_parallel(
        spec_paths=spec_paths,
        conventions_path=conventions_path,
        config=cfg,
        repo_root=_repo_root(),
    )


@mcp.tool()
async def escalate(
    handover_path: str,
    preset: str | None = None,
    escalator: str | None = None,
) -> dict:
    """Pick up a stuck handover and try to resolve it.

    Args:
        handover_path: Path to the handover doc (e.g.
            ".cascade/handovers/02-name.md").
        preset: Override the configured preset for this call.
        escalator: Override the escalator model for this call.

    Returns {"status": "resolved" | "stuck", "details": str, ...}.
    """
    cfg = _config()
    if cfg.disabled:
        return {"status": "error", "details": DISABLED_MESSAGE}
    cfg = cfg.with_overrides(preset=preset, escalator=escalator)
    return await escalate_tool.escalate(
        handover_path=handover_path,
        config=cfg,
        repo_root=_repo_root(),
    )


@mcp.tool()
async def review(
    diff_range: str = "HEAD",
    preset: str | None = None,
    reviewer: str | None = None,
) -> dict:
    """Review the diff against the current plan.

    Args:
        diff_range: git diff range; "HEAD" (default) reviews uncommitted
            changes. Other values are passed verbatim to `git diff`.
        preset: Override the configured preset for this call.
        reviewer: Override the reviewer model for this call.

    Writes `.cascade/review.md` with structured findings.
    """
    cfg = _config()
    if cfg.disabled:
        return {"ok": False, "error": DISABLED_MESSAGE}
    cfg = cfg.with_overrides(preset=preset, reviewer=reviewer)
    return await review_tool.review(
        diff_range=diff_range,
        config=cfg,
        repo_root=_repo_root(),
    )


@mcp.tool()
def status() -> dict:
    """Report current cascade configuration and recent runs."""
    cfg = _config()
    dirs = artifacts.init_cascade_dir(_repo_root())
    return {
        **cfg.as_dict(),
        "repo_root": str(dirs.root),
        "recent_runs": artifacts.recent_runs(dirs, limit=5),
    }


def main() -> None:
    """Entry point for the `cascade-mcp-server` console script."""
    mcp.run()


if __name__ == "__main__":  # pragma: no cover
    main()
