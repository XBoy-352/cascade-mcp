"""cascade.review tool.

Computes a git diff for the requested range, hands it to the reviewer
subprocess, and returns the path to the resulting review.md.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from cascade_mcp import artifacts, prompts
from cascade_mcp.config import Config
from cascade_mcp.subprocess_wrapper import run_claude_subprocess

REVIEWER_TOOLS = ["Read", "Glob", "Grep", "Bash", "Write"]
DIFF_INLINE_LIMIT = 100_000  # chars; beyond this we point at a file instead


async def _git_diff(diff_range: str, cwd: Path) -> tuple[bool, str, str]:
    """Run `git diff <range>` and return (ok, stdout, stderr).

    Empty range/HEAD means uncommitted changes. We use --no-color and
    -U3 (default) to keep the diff parseable.
    """
    if diff_range == "HEAD":
        cmd = ["git", "diff", "HEAD", "--no-color"]
    else:
        cmd = ["git", "diff", "--no-color", diff_range]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_b, stderr_b = await proc.communicate()
    return (
        proc.returncode == 0,
        stdout_b.decode("utf-8", errors="replace"),
        stderr_b.decode("utf-8", errors="replace"),
    )


def _build_user_message(
    diff_text: str, dirs: artifacts.CascadeDirs, repo_root: Path
) -> str:
    rel_plan = dirs.plan.relative_to(repo_root)
    rel_review = dirs.review.relative_to(repo_root)
    if len(diff_text) > DIFF_INLINE_LIMIT:
        # Stash the diff to a file the reviewer can read in chunks.
        diff_file = dirs.cascade / "diff.patch"
        diff_file.write_text(diff_text)
        diff_block = (
            f"The diff is large ({len(diff_text)} chars). Read it from "
            f"`{diff_file.relative_to(repo_root)}`."
        )
    else:
        diff_block = "```diff\n" + diff_text + "\n```"

    return "\n".join(
        [
            f"# Plan: {rel_plan}",
            "(Read it before reviewing.)",
            "",
            "# Diff",
            "",
            diff_block,
            "",
            "# Output",
            "",
            f"Write `{rel_review}`. Reply with one line.",
        ]
    )


async def review(
    *,
    diff_range: str,
    config: Config,
    repo_root: Path,
    timeout: int = 600,
) -> dict:
    dirs = artifacts.init_cascade_dir(repo_root)

    if not dirs.plan.exists():
        return {"ok": False, "error": "no plan.md found; run cascade.plan first"}

    ok, diff_text, diff_err = await _git_diff(diff_range, repo_root)
    if not ok:
        return {"ok": False, "error": f"git diff failed: {diff_err.strip()}"}
    if not diff_text.strip():
        return {"ok": False, "error": "empty diff — nothing to review"}

    user_message = _build_user_message(diff_text, dirs, repo_root)
    system_prompt = prompts.load("reviewer")

    result = await run_claude_subprocess(
        prompt=user_message,
        model=config.reviewer,
        cwd=repo_root,
        allowed_tools=REVIEWER_TOOLS,
        extra_args=["--append-system-prompt", system_prompt],
        timeout=timeout,
    )

    review_exists = dirs.review.exists()

    from cascade_mcp.cost import tier_cost_entry
    cost_entry = tier_cost_entry(result.usage, config.reviewer, "reviewer")

    payload = {
        "ok": result.ok and review_exists,
        "review_path": str(dirs.review.relative_to(repo_root)) if review_exists else None,
        "model": config.reviewer,
        "diff_size": len(diff_text),
        "duration_s": round(result.duration_s, 2),
        "summary": result.text.strip()[:500] if result.ok else "",
        "stderr": result.stderr if not result.ok else "",
        "cost": cost_entry,
    }
    run_payload = {k: v for k, v in payload.items() if k != "stderr"}
    artifacts.record_run(dirs, "review", run_payload)
    return payload
