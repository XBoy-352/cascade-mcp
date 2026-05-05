"""Filesystem layout for cascade artifacts.

`.cascade/` lives at the repo root. It's the message bus between tiers:
no in-memory state crosses subprocess boundaries.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

import yaml

CASCADE_DIRNAME = ".cascade"
SUBDIRS = ("specs", "handovers", "work", "runs")
GITIGNORE_BODY = "work/\nruns/\n"


@dataclass
class CascadeDirs:
    root: Path  # repo root
    cascade: Path  # .cascade/
    specs: Path
    handovers: Path
    work: Path
    runs: Path

    @property
    def plan(self) -> Path:
        return self.cascade / "plan.md"

    @property
    def review(self) -> Path:
        return self.cascade / "review.md"

    def spec_path(self, prefix: str, name: str) -> Path:
        return self.specs / f"{prefix}-{_slug(name)}.md"

    def handover_path(self, prefix: str, name: str) -> Path:
        return self.handovers / f"{prefix}-{_slug(name)}.md"

    def work_dir(self, prefix: str) -> Path:
        return self.work / prefix


def _slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", name.strip().lower()).strip("-")
    return s or "task"


def init_cascade_dir(repo_root: Path) -> CascadeDirs:
    """Create `.cascade/` and subdirs if missing. Idempotent."""
    cascade = repo_root / CASCADE_DIRNAME
    cascade.mkdir(exist_ok=True)
    dirs = CascadeDirs(
        root=repo_root,
        cascade=cascade,
        specs=cascade / "specs",
        handovers=cascade / "handovers",
        work=cascade / "work",
        runs=cascade / "runs",
    )
    for d in (dirs.specs, dirs.handovers, dirs.work, dirs.runs):
        d.mkdir(exist_ok=True)
    gi = cascade / ".gitignore"
    if not gi.exists():
        gi.write_text(GITIGNORE_BODY)
    return dirs


def write_plan(dirs: CascadeDirs, content: str) -> Path:
    dirs.plan.write_text(content)
    return dirs.plan


def write_spec(dirs: CascadeDirs, prefix: str, name: str, content: str) -> Path:
    p = dirs.spec_path(prefix, name)
    p.write_text(content)
    return p


def list_specs(dirs: CascadeDirs) -> list[Path]:
    return sorted(dirs.specs.glob("*.md"))


def list_handovers(dirs: CascadeDirs) -> list[Path]:
    return sorted(dirs.handovers.glob("*.md"))


def parse_handover(content: str) -> tuple[dict, str]:
    """Split a handover doc into (frontmatter_dict, markdown_body).

    Returns ({}, content) if no frontmatter is present or it fails to
    parse — never raises. Callers should treat missing fields as
    optional.
    """
    if not content.startswith("---\n"):
        return {}, content
    parts = content.split("---\n", 2)
    if len(parts) < 3:
        return {}, content
    try:
        fm = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError:
        return {}, content
    if not isinstance(fm, dict):
        return {}, content
    return fm, parts[2]


def append_handover(path: Path, section: str) -> None:
    """Append a section to an existing handover doc."""
    with path.open("a") as f:
        if not section.startswith("\n"):
            f.write("\n")
        f.write(section)
        if not section.endswith("\n"):
            f.write("\n")


def record_run(dirs: CascadeDirs, kind: str, payload: dict) -> Path:
    """Append a small JSON record for `cascade.status` to surface."""
    ts = int(time.time())
    fname = dirs.runs / f"{ts}-{kind}.json"
    payload = {"kind": kind, "ts": ts, **payload}
    fname.write_text(json.dumps(payload, indent=2))
    return fname


def recent_runs(dirs: CascadeDirs, limit: int = 5) -> list[dict]:
    files = sorted(dirs.runs.glob("*.json"), reverse=True)[:limit]
    out: list[dict] = []
    for f in files:
        try:
            out.append(json.loads(f.read_text()))
        except (OSError, json.JSONDecodeError):
            continue
    return out


def cleanup_work(dirs: CascadeDirs) -> None:
    """Remove per-task scratch dirs but keep plans/specs/handovers/reviews."""
    if not dirs.work.exists():
        return
    for child in dirs.work.iterdir():
        _rm_tree(child)


def _rm_tree(p: Path) -> None:
    if p.is_dir() and not p.is_symlink():
        for c in p.iterdir():
            _rm_tree(c)
        p.rmdir()
    else:
        p.unlink(missing_ok=True)


def plan_spec_states(dirs: CascadeDirs, recent_run_limit: int = 20) -> list[dict]:
    """Classify each spec as completed / handover / pending."""
    runs = recent_runs(dirs, limit=recent_run_limit)
    completed_stems: set[str] = set()
    for r in runs:
        for entry in r.get("completed") or []:
            # entries are relative paths like ".cascade/specs/01-foo.md"
            completed_stems.add(Path(entry).stem)

    out: list[dict] = []
    for spec in list_specs(dirs):
        stem = spec.stem
        if (dirs.handovers / spec.name).exists():
            state = "handover"
        elif stem in completed_stems:
            state = "completed"
        else:
            state = "pending"
        out.append({"spec": spec.name, "state": state})
    return out


def find_repo_root(start: Path) -> Path:
    """Walk up from `start` looking for a `.git/` dir; fall back to start."""
    cur = start.resolve()
    for p in [cur, *cur.parents]:
        if (p / ".git").exists():
            return p
    return cur
