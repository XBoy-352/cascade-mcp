"""cascade.plan tool.

Spawns the planner tier as a `claude -p` subprocess. The planner writes
plan.md and specs/NN-name.md into `.cascade/` under the working repo;
this tool just wires up inputs/outputs and records the run.
"""

from __future__ import annotations

from pathlib import Path

from cascade_mcp import artifacts, prompts
from cascade_mcp.config import Config
from cascade_mcp.subprocess_wrapper import run_claude_subprocess

PLANNER_TOOLS = ["Read", "Glob", "Grep", "Write", "Edit"]


def _build_user_message(brief: str, context_paths: list[str], dirs: artifacts.CascadeDirs) -> str:
    """Frame the brief + context for the planner subprocess.

    The system prompt (from planner.md) is appended via
    --append-system-prompt; the user message is just task-specific
    inputs.
    """
    lines: list[str] = []
    lines.append("# Brief")
    lines.append("")
    lines.append(brief.strip())
    lines.append("")
    if context_paths:
        lines.append("# Context paths to read first")
        lines.append("")
        for p in context_paths:
            lines.append(f"- {p}")
        lines.append("")
    lines.append("# Output locations")
    lines.append("")
    lines.append(f"- Plan: `{dirs.plan.relative_to(dirs.root)}`")
    lines.append(f"- Specs: `{dirs.specs.relative_to(dirs.root)}/NN-name.md`")
    lines.append("")
    lines.append(
        "Write these files now. Reply with a one-line summary, not the spec contents."
    )
    return "\n".join(lines)


async def plan(
    *,
    brief: str,
    context_paths: list[str] | None,
    config: Config,
    repo_root: Path,
    timeout: int = 600,
) -> dict:
    """Run the planner. Returns a small dict for the orchestrator."""
    dirs = artifacts.init_cascade_dir(repo_root)
    system_prompt = prompts.load("planner")
    user_message = _build_user_message(brief, context_paths or [], dirs)

    result = await run_claude_subprocess(
        prompt=user_message,
        model=config.planner,
        cwd=repo_root,
        allowed_tools=PLANNER_TOOLS,
        extra_args=["--append-system-prompt", system_prompt],
        timeout=timeout,
    )

    specs_written = [str(p.relative_to(repo_root)) for p in artifacts.list_specs(dirs)]
    plan_exists = dirs.plan.exists()

    from cascade_mcp.cost import tier_cost_entry
    cost_entry = tier_cost_entry(result.usage, config.planner, "planner")

    payload = {
        "ok": result.ok and plan_exists,
        "plan_path": str(dirs.plan.relative_to(repo_root)) if plan_exists else None,
        "specs": specs_written,
        "model": config.planner,
        "duration_s": round(result.duration_s, 2),
        "summary": result.text.strip() if result.ok else "",
        "stderr": result.stderr if not result.ok else "",
        "cost": cost_entry,
    }
    run_payload = {k: v for k, v in payload.items() if k != "stderr"}
    artifacts.record_run(dirs, "plan", run_payload)
    return payload
