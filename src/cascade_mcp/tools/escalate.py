"""cascade.escalate tool.

Reads a handover doc, locates its companion spec, runs the escalator
subprocess. The escalator either appends a "resolved" section to the
handover or appends another "stuck" section.

Resolution status is detected by re-parsing the handover after the
subprocess exits and looking for a fresh "(resolved)" section that
wasn't there before. We snapshot length-before so a flaky escalator
that produces no output is reported as stuck rather than silently
resolved.
"""

from __future__ import annotations

import re
from pathlib import Path

from cascade_mcp import artifacts, prompts
from cascade_mcp.config import Config
from cascade_mcp.subprocess_wrapper import run_claude_subprocess

ESCALATOR_TOOLS = ["Read", "Write", "Edit", "Bash", "Glob", "Grep"]
RESOLVED_RE = re.compile(r"\(resolved\)", re.IGNORECASE)


def _find_spec_for_handover(
    handover_path: Path, dirs: artifacts.CascadeDirs
) -> Path | None:
    """Match handover NN-name.md to specs/NN-name.md."""
    candidate = dirs.specs / handover_path.name
    return candidate if candidate.exists() else None


def _build_user_message(
    handover_path: Path,
    handover_body: str,
    spec_path: Path | None,
    spec_body: str | None,
    repo_root: Path,
) -> str:
    rel_handover = handover_path.relative_to(repo_root)
    lines = [
        f"# Handover: {rel_handover}",
        "",
        handover_body.strip(),
        "",
    ]
    if spec_path is not None and spec_body is not None:
        rel_spec = spec_path.relative_to(repo_root)
        lines += [f"# Original spec: {rel_spec}", "", spec_body.strip(), ""]
    lines += [
        "# Your task",
        "",
        f"Resolve this task or append another stuck section to `{rel_handover}`.",
        "Don't redo what's already in 'What I ruled out'.",
    ]
    return "\n".join(lines)


async def escalate(
    *,
    handover_path: str,
    config: Config,
    repo_root: Path,
    timeout: int = 600,
) -> dict:
    dirs = artifacts.init_cascade_dir(repo_root)

    hp = Path(handover_path)
    if not hp.is_absolute():
        hp = repo_root / hp
    if not hp.exists():
        return {"status": "error", "details": f"handover not found: {handover_path}"}

    handover_text_before = hp.read_text()
    fm, body = artifacts.parse_handover(handover_text_before)

    spec_path = _find_spec_for_handover(hp, dirs)
    spec_body = spec_path.read_text() if spec_path is not None else None

    user_message = _build_user_message(
        hp, body, spec_path, spec_body, repo_root
    )
    system_prompt = prompts.load("escalator")

    result = await run_claude_subprocess(
        prompt=user_message,
        model=config.escalator,
        cwd=repo_root,
        allowed_tools=ESCALATOR_TOOLS,
        extra_args=["--append-system-prompt", system_prompt],
        timeout=timeout,
    )

    handover_text_after = hp.read_text()
    appended = handover_text_after[len(handover_text_before):]

    # We treat the run as resolved only if the escalator added new
    # content marking it so. A clean exit without an append doesn't
    # count.
    is_resolved = bool(appended.strip()) and bool(RESOLVED_RE.search(appended))

    from cascade_mcp.cost import tier_cost_entry
    cost_entry = tier_cost_entry(result.usage, config.escalator, "escalator")

    payload: dict
    if is_resolved:
        payload = {
            "status": "resolved",
            "handover": str(hp.relative_to(repo_root)),
            "model": config.escalator,
            "details": result.text.strip()[:500],
            "duration_s": round(result.duration_s, 2),
            "cost": cost_entry,
        }
    else:
        payload = {
            "status": "stuck",
            "handover": str(hp.relative_to(repo_root)),
            "model": config.escalator,
            "details": (result.text.strip() or result.stderr.strip())[:500],
            "duration_s": round(result.duration_s, 2),
            "cost": cost_entry,
        }

    artifacts.record_run(
        dirs,
        "escalate",
        {
            "status": payload["status"],
            "handover": payload["handover"],
            "model": config.escalator,
            "cost": cost_entry,
        },
    )
    return payload
