"""Configuration loading.

Resolution order (lowest priority first):
  1. Built-in defaults (DEFAULT_PRESETS, DEFAULT_PRESET_NAME)
  2. ~/.cascade/config.yaml — `preset:` key + `presets:` overrides
  3. Environment variables: CASCADE_PRESET, CASCADE_*_MODEL
  4. Per-call overrides supplied at the tool boundary

Per-call overrides are applied by `Config.with_overrides`. Env vars and
the YAML file are read once at startup by `load_config`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PRESET_NAME = "opus_haiku"

DEFAULT_PRESETS: dict[str, dict[str, str]] = {
    "opus_haiku": {
        "planner": "opus",
        "worker": "haiku",
        "escalator": "sonnet",
        "reviewer": "opus",
    },
    "opus_sonnet": {
        "planner": "opus",
        "worker": "sonnet",
        "escalator": "opus",
        "reviewer": "opus",
    },
    "sonnet_haiku": {
        "planner": "sonnet",
        "worker": "haiku",
        "escalator": "sonnet",
        "reviewer": "sonnet",
    },
    "cheap": {
        "planner": "sonnet",
        "worker": "haiku",
        "escalator": "haiku",
        "reviewer": "sonnet",
    },
}

DEFAULT_MAX_PARALLEL = 8

TIER_KEYS = ("planner", "worker", "escalator", "reviewer")
TIER_ENV = {
    "planner": "CASCADE_PLANNER_MODEL",
    "worker": "CASCADE_WORKER_MODEL",
    "escalator": "CASCADE_ESCALATOR_MODEL",
    "reviewer": "CASCADE_REVIEWER_MODEL",
}


@dataclass(frozen=True)
class Config:
    preset: str
    planner: str
    worker: str
    escalator: str
    reviewer: str
    max_parallel: int
    disabled: bool
    disable_workers: bool
    presets: dict[str, dict[str, str]]

    def model_for(self, tier: str) -> str:
        if tier not in TIER_KEYS:
            raise ValueError(f"unknown tier: {tier}")
        return getattr(self, tier)

    def with_overrides(
        self,
        *,
        preset: str | None = None,
        planner: str | None = None,
        worker: str | None = None,
        escalator: str | None = None,
        reviewer: str | None = None,
    ) -> "Config":
        """Return a new Config with per-call overrides applied.

        `preset` switches the whole tier set, then individual tier
        overrides apply on top.
        """
        cfg = self
        if preset is not None:
            if preset not in cfg.presets:
                raise ValueError(
                    f"unknown preset {preset!r}; have {sorted(cfg.presets)}"
                )
            tiers = cfg.presets[preset]
            cfg = replace(cfg, preset=preset, **tiers)
        overrides = {
            "planner": planner,
            "worker": worker,
            "escalator": escalator,
            "reviewer": reviewer,
        }
        applied = {k: v for k, v in overrides.items() if v is not None}
        if applied:
            cfg = replace(cfg, **applied)
        return cfg

    def as_dict(self) -> dict[str, Any]:
        return {
            "preset": self.preset,
            "planner": self.planner,
            "worker": self.worker,
            "escalator": self.escalator,
            "reviewer": self.reviewer,
            "max_parallel": self.max_parallel,
            "disabled": self.disabled,
            "disabled_workers": self.disable_workers,
        }


def _config_path() -> Path:
    override = os.environ.get("CASCADE_CONFIG")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".cascade" / "config.yaml"


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as e:
        raise ValueError(f"invalid YAML in {path}: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping at the top level")
    return data


def _truthy(value: str | None) -> bool:
    if not value:
        return False
    return value.strip().lower() in ("1", "true", "yes", "on")


def _merge_presets(file_presets: Any) -> dict[str, dict[str, str]]:
    """Merge built-in presets with user overrides from YAML.

    Users can add new presets and partially override built-in ones.
    Missing tiers fall through to the built-in.
    """
    merged = {k: dict(v) for k, v in DEFAULT_PRESETS.items()}
    if not file_presets:
        return merged
    if not isinstance(file_presets, dict):
        raise ValueError("`presets` must be a mapping")
    for name, tiers in file_presets.items():
        if not isinstance(tiers, dict):
            raise ValueError(f"preset {name!r} must be a mapping of tier→model")
        existing = merged.get(name, {})
        merged[name] = {**existing, **tiers}
    return merged


def load_config(env: dict[str, str] | None = None, yaml_path: Path | None = None) -> Config:
    """Build a Config from YAML + env vars.

    `env` defaults to os.environ but is injectable for tests. Same for
    `yaml_path`.
    """
    env = dict(os.environ) if env is None else env
    path = yaml_path if yaml_path is not None else _config_path()
    data = _read_yaml(path)

    presets = _merge_presets(data.get("presets"))

    preset_name = env.get("CASCADE_PRESET") or data.get("preset") or DEFAULT_PRESET_NAME
    if preset_name not in presets:
        raise ValueError(
            f"unknown preset {preset_name!r}; have {sorted(presets)}"
        )

    tiers = dict(presets[preset_name])
    for tier in TIER_KEYS:
        v = env.get(TIER_ENV[tier])
        if v:
            tiers[tier] = v

    max_parallel_raw = env.get("CASCADE_MAX_PARALLEL") or data.get("max_parallel") or DEFAULT_MAX_PARALLEL
    try:
        max_parallel = int(max_parallel_raw)
    except (TypeError, ValueError) as e:
        raise ValueError(f"max_parallel must be an integer, got {max_parallel_raw!r}") from e
    if max_parallel < 1:
        raise ValueError("max_parallel must be >= 1")

    return Config(
        preset=preset_name,
        planner=tiers["planner"],
        worker=tiers["worker"],
        escalator=tiers["escalator"],
        reviewer=tiers["reviewer"],
        max_parallel=max_parallel,
        disabled=_truthy(env.get("CASCADE_DISABLED")),
        disable_workers=_truthy(env.get("CASCADE_DISABLE_WORKERS")),
        presets=presets,
    )
