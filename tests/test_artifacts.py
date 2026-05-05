from pathlib import Path

from cascade_mcp.artifacts import (
    append_handover,
    cleanup_work,
    init_cascade_dir,
    list_specs,
    parse_handover,
    plan_spec_states,
    record_run,
    recent_runs,
    write_plan,
    write_spec,
)


def test_init_creates_layout(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    assert dirs.cascade.is_dir()
    assert dirs.specs.is_dir()
    assert dirs.handovers.is_dir()
    assert dirs.work.is_dir()
    assert dirs.runs.is_dir()
    assert (dirs.cascade / ".gitignore").read_text() == "work/\nruns/\n"


def test_init_is_idempotent(tmp_path: Path):
    init_cascade_dir(tmp_path)
    # Second call should not raise.
    dirs = init_cascade_dir(tmp_path)
    assert dirs.cascade.is_dir()


def test_write_and_list_specs(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    write_spec(dirs, "01", "Auth Middleware", "spec body 1")
    write_spec(dirs, "02", "Rate Limiter!!", "spec body 2")
    specs = list_specs(dirs)
    assert [p.name for p in specs] == ["01-auth-middleware.md", "02-rate-limiter.md"]
    assert specs[0].read_text() == "spec body 1"


def test_write_plan(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    write_plan(dirs, "# Plan")
    assert dirs.plan.read_text() == "# Plan"


def test_parse_handover_with_frontmatter():
    content = (
        "---\n"
        "status: stuck\n"
        "tier: haiku\n"
        "task: 02-auth\n"
        "---\n"
        "# Body\n\nstuck on AuthValidator\n"
    )
    fm, body = parse_handover(content)
    assert fm == {"status": "stuck", "tier": "haiku", "task": "02-auth"}
    assert body.startswith("# Body")


def test_parse_handover_without_frontmatter():
    content = "# Plain\n\nno frontmatter here\n"
    fm, body = parse_handover(content)
    assert fm == {}
    assert body == content


def test_parse_handover_malformed_frontmatter():
    # Not a dict — should fall back to empty.
    content = "---\n- just\n- a\n- list\n---\nbody\n"
    fm, body = parse_handover(content)
    assert fm == {}


def test_append_handover(tmp_path: Path):
    p = tmp_path / "handover.md"
    p.write_text("# Initial\n\nfirst section\n")
    append_handover(p, "## Sonnet escalation\n\nresolved\n")
    text = p.read_text()
    assert "first section" in text
    assert "## Sonnet escalation" in text


def test_record_and_recent_runs(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    record_run(dirs, "plan", {"specs": 3, "ok": True})
    record_run(dirs, "implement", {"completed": ["01"], "failed": []})
    runs = recent_runs(dirs, limit=5)
    assert len(runs) == 2
    kinds = {r["kind"] for r in runs}
    assert kinds == {"plan", "implement"}


def test_cleanup_work_clears_scratch(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    scratch = dirs.work / "01"
    scratch.mkdir()
    (scratch / "x.txt").write_text("scratch")
    cleanup_work(dirs)
    assert dirs.work.exists()
    assert list(dirs.work.iterdir()) == []


def test_write_spec_accepts_string_prefix(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    write_spec(dirs, "03a", "foo", "body")
    assert (dirs.specs / "03a-foo.md").read_text() == "body"


def test_plan_spec_states_pending_when_no_runs(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    write_spec(dirs, "01", "foo", "spec body 1")
    write_spec(dirs, "02", "bar", "spec body 2")
    states = plan_spec_states(dirs)
    assert len(states) == 2
    assert states[0] == {"spec": "01-foo.md", "state": "pending"}
    assert states[1] == {"spec": "02-bar.md", "state": "pending"}


def test_plan_spec_states_handover_when_file_exists(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    write_spec(dirs, "01", "foo", "spec body")
    (dirs.handovers / "01-foo.md").write_text("# Handover\nStuck on something\n")
    states = plan_spec_states(dirs)
    assert len(states) == 1
    assert states[0] == {"spec": "01-foo.md", "state": "handover"}


def test_plan_spec_states_completed_from_recent_runs(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    write_spec(dirs, "01", "foo", "spec body")
    write_spec(dirs, "02", "bar", "spec body")
    record_run(dirs, "implement", {"completed": [".cascade/specs/01-foo.md"]})
    states = plan_spec_states(dirs)
    assert len(states) == 2
    assert states[0] == {"spec": "01-foo.md", "state": "completed"}
    assert states[1] == {"spec": "02-bar.md", "state": "pending"}


def test_plan_spec_states_handover_beats_completed(tmp_path: Path):
    dirs = init_cascade_dir(tmp_path)
    write_spec(dirs, "01", "foo", "spec body")
    (dirs.handovers / "01-foo.md").write_text("# Handover\n")
    record_run(dirs, "implement", {"completed": [".cascade/specs/01-foo.md"]})
    states = plan_spec_states(dirs)
    assert len(states) == 1
    assert states[0] == {"spec": "01-foo.md", "state": "handover"}
