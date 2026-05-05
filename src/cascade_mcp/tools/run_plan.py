"""cascade.run_plan tool.

Reads every spec in .cascade/specs/, parses YAML frontmatter to extract
depends_on, topologically sorts into waves with Kahn's algorithm, then
runs each wave through implement_parallel(..., auto_escalate=True).
"""

from __future__ import annotations

import time
from pathlib import Path

from cascade_mcp import artifacts
from cascade_mcp.config import Config
from cascade_mcp.tools.implement import implement_parallel


async def run_plan(
    *,
    conventions_path: str | None,
    config: Config,
    repo_root: Path,
    timeout: int = 600,
) -> dict:
    """Execute every spec in .cascade/specs/ in dependency-ordered waves."""
    dirs = artifacts.init_cascade_dir(repo_root)
    if not dirs.plan.exists():
        return {"ok": False, "error": "no plan.md found; run cascade.plan first"}

    specs = artifacts.list_specs(dirs)
    if not specs:
        return {"ok": False, "error": "no specs found in .cascade/specs/"}

    # id (stem) -> path
    id_to_path = {p.stem: p for p in specs}
    # id -> set(deps)
    deps: dict[str, set[str]] = {}
    for p in specs:
        fm, _ = artifacts.parse_handover(p.read_text())
        raw = fm.get("depends_on") or []
        if not isinstance(raw, list):
            raw = []
        # Drop deps that don't refer to a known spec (defensive against typos)
        deps[p.stem] = {d for d in raw if d in id_to_path}

    waves = _topo_waves(deps)  # list[list[str]]

    started = time.monotonic()
    completed: list[str] = []
    handovers: list[str] = []
    crashed: list[str] = []
    wave_results: list[dict] = []

    for wave_ids in waves:
        wave_paths = [str(id_to_path[i]) for i in wave_ids]
        res = await implement_parallel(
            spec_paths=wave_paths,
            conventions_path=conventions_path,
            config=config,
            repo_root=repo_root,
            timeout=timeout,
            auto_escalate=True,
        )
        wave_results.append(res)
        completed += res.get("completed", [])
        handovers += res.get("handovers", [])
        crashed += res.get("crashed", [])
        # Stop early if a wave crashed — downstream specs depend on this one.
        if crashed:
            break

    payload = {
        "ok": not crashed and not handovers,
        "waves": len(waves),
        "specs_total": len(specs),
        "completed": completed,
        "handovers": handovers,
        "crashed": crashed,
        "duration_s": round(time.monotonic() - started, 2),
        "wave_results": wave_results,
    }
    artifacts.record_run(
        dirs, "run_plan", {k: v for k, v in payload.items() if k != "wave_results"}
    )
    return payload


def _topo_waves(deps: dict[str, set[str]]) -> list[list[str]]:
    """Kahn's algorithm grouped into waves. Raises ValueError on cycle."""
    remaining = {k: set(v) for k, v in deps.items()}
    waves: list[list[str]] = []
    while remaining:
        ready = sorted(k for k, d in remaining.items() if not d)
        if not ready:
            raise ValueError(f"dependency cycle among specs: {sorted(remaining)}")
        waves.append(ready)
        for k in ready:
            del remaining[k]
        for d in remaining.values():
            d.difference_update(ready)
    return waves
