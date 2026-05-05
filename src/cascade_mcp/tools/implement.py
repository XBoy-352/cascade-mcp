"""cascade.implement_parallel tool.

Spawns one worker subprocess per spec via asyncio.gather, capped at
config.max_parallel. Each worker gets:

- The spec body inlined into the user message.
- A scratch dir at .cascade/work/NN/ (cwd of the subprocess) for
  exploratory writes that shouldn't conflict with siblings.
- Read access to the repo root via --add-dir (so the worker can see
  the rest of the codebase, not just its scratch).
- Permission to Write/Edit repo files when the spec calls for it.

A worker either succeeds (returns its summary) or writes a handover
doc at `.cascade/handovers/NN-name.md` and stops. We classify the
outcome based on whether the handover file exists post-run.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from cascade_mcp import artifacts, prompts
from cascade_mcp.config import Config
from cascade_mcp.subprocess_wrapper import SubprocessResult, run_claude_subprocess

WORKER_TOOLS = ["Read", "Write", "Edit", "Bash", "Glob", "Grep"]

# Match plan-style spec filenames: 01-name.md, 03a-name.md, 02-other-thing.md, ...
SPEC_NAME_RE = re.compile(r"^(\d+[a-z]*)-(.+)\.md$")


def _parse_spec_name(spec_path: Path) -> tuple[str, str]:
    m = SPEC_NAME_RE.match(spec_path.name)
    if not m:
        raise ValueError(
            f"spec filename must match NNN[a-z]-name.md: {spec_path.name}"
        )
    return m.group(1), m.group(2)


def _build_user_message(
    spec_path: Path,
    spec_body: str,
    handover_path: Path,
    conventions: str | None,
    repo_root: Path,
) -> str:
    rel_spec = spec_path.relative_to(repo_root)
    rel_handover = handover_path.relative_to(repo_root)
    lines = [
        f"# Spec: {rel_spec}",
        "",
        spec_body.strip(),
        "",
    ]
    if conventions:
        lines += ["# Conventions", "", conventions.strip(), ""]
    lines += [
        "# If you get stuck",
        "",
        f"Write a handover doc to `{rel_handover}` and stop. Do not guess.",
        "",
        "Begin.",
    ]
    return "\n".join(lines)


async def _run_one(
    spec_path: Path,
    *,
    config: Config,
    repo_root: Path,
    dirs: artifacts.CascadeDirs,
    conventions: str | None,
    timeout: int,
    semaphore: asyncio.Semaphore,
) -> dict:
    prefix, name = _parse_spec_name(spec_path)
    scratch = dirs.work_dir(prefix)
    scratch.mkdir(parents=True, exist_ok=True)
    handover_path = dirs.handover_path(prefix, name)

    spec_body = spec_path.read_text()
    user_message = _build_user_message(
        spec_path, spec_body, handover_path, conventions, repo_root
    )
    system_prompt = prompts.load("implementer")

    async with semaphore:
        result = await run_claude_subprocess(
            prompt=user_message,
            model=config.worker,
            cwd=scratch,
            allowed_tools=WORKER_TOOLS,
            add_dirs=[repo_root],
            extra_args=["--append-system-prompt", system_prompt],
            timeout=timeout,
        )

    return _classify(spec_path, handover_path, result, dirs, repo_root)


def _classify(
    spec_path: Path,
    handover_path: Path,
    result: SubprocessResult,
    dirs: artifacts.CascadeDirs,
    repo_root: Path,
) -> dict:
    """Decide whether this worker completed, escalated, or crashed.

    Order matters: a handover file takes precedence over exit code,
    because a worker may have written one and then exited 0.
    """
    from cascade_mcp.cost import tier_cost_entry
    rel_spec = str(spec_path.relative_to(repo_root))
    cost_entry = tier_cost_entry(result.usage, "", "worker")
    common = {
        "spec": rel_spec,
        "model": "",  # filled by caller
        "duration_s": round(result.duration_s, 2),
        "summary": result.text.strip()[:1000] if result.ok else "",
        "cost": cost_entry,
    }
    if handover_path.exists():
        return {
            **common,
            "outcome": "handover",
            "handover": str(handover_path.relative_to(repo_root)),
        }
    if not result.ok:
        return {
            **common,
            "outcome": "crashed",
            "stderr": result.stderr[-500:],
            "returncode": result.returncode,
        }
    return {**common, "outcome": "completed"}


async def implement_parallel(
    *,
    spec_paths: list[str],
    conventions_path: str | None,
    config: Config,
    repo_root: Path,
    timeout: int = 600,
    auto_escalate: bool = False,
) -> dict:
    """Run workers in parallel; return classified results.

    Empty `spec_paths` is a caller error — surface it instead of silently
    succeeding.
    """
    if not spec_paths:
        return {"ok": False, "error": "no specs provided"}

    dirs = artifacts.init_cascade_dir(repo_root)
    conventions: str | None = None
    if conventions_path:
        cp = Path(conventions_path)
        if not cp.is_absolute():
            cp = repo_root / cp
        if cp.exists():
            conventions = cp.read_text()

    resolved_specs: list[Path] = []
    for s in spec_paths:
        p = Path(s)
        if not p.is_absolute():
            p = repo_root / p
        if not p.exists():
            return {"ok": False, "error": f"spec not found: {s}"}
        resolved_specs.append(p)

    semaphore = asyncio.Semaphore(config.max_parallel)
    tasks = [
        _run_one(
            sp,
            config=config,
            repo_root=repo_root,
            dirs=dirs,
            conventions=conventions,
            timeout=timeout,
            semaphore=semaphore,
        )
        for sp in resolved_specs
    ]
    results = await asyncio.gather(*tasks, return_exceptions=False)
    for r in results:
        r["model"] = config.worker
        r["cost"]["model"] = config.worker

    resolved: list[str] = []
    if auto_escalate:
        from cascade_mcp.tools import escalate as escalate_tool

        for r in results:
            if r["outcome"] != "handover":
                continue
            esc = await escalate_tool.escalate(
                handover_path=r["handover"],
                config=config,
                repo_root=repo_root,
                timeout=timeout,
            )
            if esc.get("status") == "resolved":
                r["outcome"] = "resolved"
                resolved.append(r["spec"])

    completed = [r["spec"] for r in results if r["outcome"] == "completed"]
    completed.extend([r["spec"] for r in results if r["outcome"] == "resolved"])
    handovers = [r["handover"] for r in results if r["outcome"] == "handover"]
    crashed = [r["spec"] for r in results if r["outcome"] == "crashed"]

    from cascade_mcp.cost import run_cost_summary
    tier_entries = [r["cost"] for r in results]
    cost_summary = run_cost_summary(tier_entries)

    payload = {
        "ok": not crashed,
        "completed": completed,
        "handovers": handovers,
        "crashed": crashed,
        "results": results,
        "resolved": len(resolved),
        "cost": cost_summary,
    }
    artifacts.record_run(
        dirs,
        "implement",
        {
            "completed": completed,
            "handovers": handovers,
            "crashed": crashed,
            "model": config.worker,
            "resolved": len(resolved),
            "cost": cost_summary,
        },
    )
    return payload
