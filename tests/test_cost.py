import pytest

from cascade_mcp.cost import (
    TokenUsage,
    compute_cost_usd,
    run_cost_summary,
    tier_cost_entry,
)


def test_compute_cost_haiku():
    usage = TokenUsage(input_tokens=1_000_000)
    cost = compute_cost_usd(usage, "haiku")
    assert cost == 1.0


def test_compute_cost_sonnet():
    usage = TokenUsage(input_tokens=1_000_000)
    cost = compute_cost_usd(usage, "sonnet")
    assert cost == 3.0


def test_compute_cost_opus():
    usage = TokenUsage(output_tokens=1_000_000)
    cost = compute_cost_usd(usage, "opus")
    assert cost == 25.0


def test_compute_cost_includes_cache():
    usage = TokenUsage(
        input_tokens=1_000_000,
        cache_creation_tokens=1_000_000,
        cache_read_tokens=1_000_000,
    )
    cost = compute_cost_usd(usage, "haiku")
    expected = (1.0 + 1.0 * 1.25 + 1.0 * 0.1)
    assert cost == pytest.approx(expected, abs=1e-6)


def test_from_parsed_handles_none():
    u = TokenUsage.from_parsed(None)
    assert u == TokenUsage()


def test_from_parsed_reads_camelcase():
    u = TokenUsage.from_parsed(
        {
            "usage": {
                "inputTokens": 10,
                "outputTokens": 20,
                "cacheCreationTokens": 3,
                "cacheReadTokens": 5,
            }
        }
    )
    assert (u.input_tokens, u.output_tokens, u.cache_creation_tokens, u.cache_read_tokens) == (10, 20, 3, 5)


def test_from_parsed_reads_top_level():
    u = TokenUsage.from_parsed(
        {
            "inputTokens": 10,
            "outputTokens": 20,
            "cacheCreationTokens": 3,
            "cacheReadTokens": 5,
        }
    )
    assert (u.input_tokens, u.output_tokens, u.cache_creation_tokens, u.cache_read_tokens) == (10, 20, 3, 5)


def test_from_parsed_defaults_missing_keys():
    u = TokenUsage.from_parsed({"inputTokens": 5})
    assert u.input_tokens == 5
    assert u.output_tokens == 0
    assert u.cache_creation_tokens == 0
    assert u.cache_read_tokens == 0


def test_token_usage_addition():
    u1 = TokenUsage(input_tokens=10, output_tokens=5)
    u2 = TokenUsage(input_tokens=20, cache_creation_tokens=3)
    u3 = u1 + u2
    assert u3.input_tokens == 30
    assert u3.output_tokens == 5
    assert u3.cache_creation_tokens == 3
    assert u3.cache_read_tokens == 0


def test_run_cost_summary_excludes_planner_from_counterfactuals():
    tier_entries = [
        {
            "tier": "planner",
            "model": "opus",
            "input_tokens": 1_000_000,
            "output_tokens": 0,
            "cache_creation_tokens": 0,
            "cache_read_tokens": 0,
            "cost_usd": 5.0,
        },
        {
            "tier": "worker",
            "model": "haiku",
            "input_tokens": 1_000_000,
            "output_tokens": 0,
            "cache_creation_tokens": 0,
            "cache_read_tokens": 0,
            "cost_usd": 1.0,
        },
    ]
    s = run_cost_summary(tier_entries)
    assert s["actual_usd"] == 6.0
    assert s["vs_all_sonnet_usd"] == 3.0
    assert s["vs_all_opus_usd"] == 5.0


def test_tier_cost_entry():
    usage = TokenUsage(input_tokens=1_000_000, output_tokens=500_000)
    entry = tier_cost_entry(usage, "sonnet", "worker")
    assert entry["tier"] == "worker"
    assert entry["model"] == "sonnet"
    assert entry["input_tokens"] == 1_000_000
    assert entry["output_tokens"] == 500_000
    assert entry["cost_usd"] == pytest.approx(10.5, abs=1e-6)
