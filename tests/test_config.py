from pathlib import Path

import pytest

from cascade_mcp.config import (
    DEFAULT_PRESET_NAME,
    DEFAULT_PRESETS,
    Config,
    load_config,
)


def test_defaults_when_no_yaml_no_env(tmp_path: Path):
    cfg = load_config(env={}, yaml_path=tmp_path / "missing.yaml")
    assert cfg.preset == DEFAULT_PRESET_NAME
    assert cfg.planner == DEFAULT_PRESETS[DEFAULT_PRESET_NAME]["planner"]
    assert cfg.worker == DEFAULT_PRESETS[DEFAULT_PRESET_NAME]["worker"]
    assert cfg.escalator == DEFAULT_PRESETS[DEFAULT_PRESET_NAME]["escalator"]
    assert cfg.reviewer == DEFAULT_PRESETS[DEFAULT_PRESET_NAME]["reviewer"]
    assert cfg.max_parallel == 8
    assert not cfg.disabled
    assert not cfg.disable_workers


def test_yaml_preset_choice(tmp_path: Path):
    p = tmp_path / "config.yaml"
    p.write_text("preset: opus_sonnet\n")
    cfg = load_config(env={}, yaml_path=p)
    assert cfg.preset == "opus_sonnet"
    assert cfg.worker == "sonnet"


def test_env_overrides_yaml_preset(tmp_path: Path):
    p = tmp_path / "config.yaml"
    p.write_text("preset: opus_haiku\n")
    cfg = load_config(env={"CASCADE_PRESET": "cheap"}, yaml_path=p)
    assert cfg.preset == "cheap"


def test_env_tier_override(tmp_path: Path):
    cfg = load_config(
        env={"CASCADE_WORKER_MODEL": "claude-sonnet-4-6"},
        yaml_path=tmp_path / "missing.yaml",
    )
    assert cfg.worker == "claude-sonnet-4-6"
    # Other tiers untouched.
    assert cfg.planner == DEFAULT_PRESETS[DEFAULT_PRESET_NAME]["planner"]


def test_yaml_can_register_custom_preset(tmp_path: Path):
    p = tmp_path / "config.yaml"
    p.write_text(
        "preset: my_custom\n"
        "presets:\n"
        "  my_custom:\n"
        "    planner: opus\n"
        "    worker: haiku\n"
        "    escalator: opus\n"
        "    reviewer: sonnet\n"
    )
    cfg = load_config(env={}, yaml_path=p)
    assert cfg.preset == "my_custom"
    assert cfg.escalator == "opus"
    assert cfg.reviewer == "sonnet"


def test_yaml_partial_override_of_builtin(tmp_path: Path):
    # User wants opus_haiku but bumps escalator to opus.
    p = tmp_path / "config.yaml"
    p.write_text(
        "preset: opus_haiku\n"
        "presets:\n"
        "  opus_haiku:\n"
        "    escalator: opus\n"
    )
    cfg = load_config(env={}, yaml_path=p)
    assert cfg.planner == "opus"  # built-in fallthrough
    assert cfg.worker == "haiku"
    assert cfg.escalator == "opus"  # overridden


def test_unknown_preset_errors(tmp_path: Path):
    with pytest.raises(ValueError, match="unknown preset"):
        load_config(env={"CASCADE_PRESET": "nope"}, yaml_path=tmp_path / "x.yaml")


def test_invalid_yaml_errors(tmp_path: Path):
    p = tmp_path / "bad.yaml"
    p.write_text(": : :\n")
    with pytest.raises(ValueError, match="invalid YAML"):
        load_config(env={}, yaml_path=p)


def test_max_parallel_from_env(tmp_path: Path):
    cfg = load_config(env={"CASCADE_MAX_PARALLEL": "4"}, yaml_path=tmp_path / "x.yaml")
    assert cfg.max_parallel == 4


def test_max_parallel_invalid(tmp_path: Path):
    with pytest.raises(ValueError):
        load_config(env={"CASCADE_MAX_PARALLEL": "0"}, yaml_path=tmp_path / "x.yaml")
    with pytest.raises(ValueError):
        load_config(env={"CASCADE_MAX_PARALLEL": "abc"}, yaml_path=tmp_path / "x.yaml")


def test_disable_flags(tmp_path: Path):
    cfg = load_config(
        env={"CASCADE_DISABLED": "1", "CASCADE_DISABLE_WORKERS": "true"},
        yaml_path=tmp_path / "x.yaml",
    )
    assert cfg.disabled
    assert cfg.disable_workers


def test_with_overrides_preset(tmp_path: Path):
    cfg = load_config(env={}, yaml_path=tmp_path / "x.yaml")
    cfg2 = cfg.with_overrides(preset="cheap")
    assert cfg2.preset == "cheap"
    assert cfg2.worker == "haiku"
    # Original unchanged (frozen).
    assert cfg.preset == DEFAULT_PRESET_NAME


def test_with_overrides_tier(tmp_path: Path):
    cfg = load_config(env={}, yaml_path=tmp_path / "x.yaml")
    cfg2 = cfg.with_overrides(worker="sonnet")
    assert cfg2.worker == "sonnet"
    assert cfg2.preset == cfg.preset


def test_with_overrides_preset_then_tier(tmp_path: Path):
    cfg = load_config(env={}, yaml_path=tmp_path / "x.yaml")
    cfg2 = cfg.with_overrides(preset="cheap", planner="opus")
    assert cfg2.preset == "cheap"
    assert cfg2.planner == "opus"  # tier override applies on top
    assert cfg2.worker == "haiku"  # from cheap preset


def test_model_for(tmp_path: Path):
    cfg = load_config(env={}, yaml_path=tmp_path / "x.yaml")
    assert cfg.model_for("planner") == cfg.planner
    with pytest.raises(ValueError, match="unknown tier"):
        cfg.model_for("bogus")
