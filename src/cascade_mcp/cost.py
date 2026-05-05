"""Token usage pricing and cost computation for cascade runs.

Prices per million tokens (input, output) and cache multipliers are
constants. TokenUsage reads camelCase keys from SubprocessResult.parsed,
supporting both nested 'usage' key and top-level placement.
"""

from __future__ import annotations

from dataclasses import dataclass

PRICES: dict[str, tuple[float, float]] = {
    "haiku": (1.0, 5.0),
    "sonnet": (3.0, 15.0),
    "opus": (5.0, 25.0),
}
CACHE_WRITE_MULT = 1.25
CACHE_READ_MULT = 0.1


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_tokens: int = 0
    cache_read_tokens: int = 0

    @classmethod
    def from_parsed(cls, parsed: dict | None) -> TokenUsage:
        if not isinstance(parsed, dict):
            return cls()
        src = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else parsed
        # claude -p --output-format json uses snake_case in the "usage" block.
        # Fall back to camelCase for forward-compat if the CLI ever changes.
        return cls(
            input_tokens=int(
                src.get("input_tokens") or src.get("inputTokens") or 0
            ),
            output_tokens=int(
                src.get("output_tokens") or src.get("outputTokens") or 0
            ),
            cache_creation_tokens=int(
                src.get("cache_creation_input_tokens")
                or src.get("cacheCreationInputTokens")
                or src.get("cacheCreationTokens")
                or 0
            ),
            cache_read_tokens=int(
                src.get("cache_read_input_tokens")
                or src.get("cacheReadInputTokens")
                or src.get("cacheReadTokens")
                or 0
            ),
        )

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_creation_tokens + other.cache_creation_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
        )


def _price_key(model: str) -> str:
    """Map a model id like 'claude-haiku-4-5' or 'sonnet' to a PRICES key."""
    m = model.lower()
    for k in ("haiku", "sonnet", "opus"):
        if k in m:
            return k
    return "sonnet"


def compute_cost_usd(usage: TokenUsage, model: str) -> float:
    in_p, out_p = PRICES[_price_key(model)]
    cost = (
        usage.input_tokens * in_p
        + usage.output_tokens * out_p
        + usage.cache_creation_tokens * in_p * CACHE_WRITE_MULT
        + usage.cache_read_tokens * in_p * CACHE_READ_MULT
    ) / 1_000_000
    return round(cost, 6)


def tier_cost_entry(usage: TokenUsage, model: str, tier: str) -> dict:
    return {
        "tier": tier,
        "model": model,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_creation_tokens": usage.cache_creation_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cost_usd": compute_cost_usd(usage, model),
    }


def run_cost_summary(tier_entries: list[dict]) -> dict:
    """Sum actual cost across all tiers and counterfactual cost
    (worker tokens only) at all-Sonnet and all-Opus rates."""
    actual = round(sum(e["cost_usd"] for e in tier_entries), 6)
    worker_usage = TokenUsage()
    for e in tier_entries:
        if e["tier"] != "worker":
            continue
        worker_usage = worker_usage + TokenUsage(
            input_tokens=e["input_tokens"],
            output_tokens=e["output_tokens"],
            cache_creation_tokens=e["cache_creation_tokens"],
            cache_read_tokens=e["cache_read_tokens"],
        )
    return {
        "actual_usd": actual,
        "vs_all_sonnet_usd": compute_cost_usd(worker_usage, "sonnet"),
        "vs_all_opus_usd": compute_cost_usd(worker_usage, "opus"),
        "tiers": tier_entries,
    }
