"""Token and cost accounting for supported LLM providers.

Google AI Studio rates verified against official paid-tier pricing (USD per 1M tokens):
- gemini-3.1-flash-lite-preview: $0.25 input / $1.50 output
- gemini-2.5-flash:              $0.30 input / $2.50 output
- gemini-2.5-flash-lite:         $0.10 input / $0.40 output
- gemini-3-flash-preview:        $0.50 input / $3.00 output
- gemini-2.5-pro:                $1.25 input / $10.00 output
"""

from __future__ import annotations

# USD per 1,000 tokens (input, output)
MODEL_RATES_PER_1K: dict[str, tuple[float, float]] = {
    "claude-sonnet-4-20250514": (0.003, 0.015),
    "claude-3-5-sonnet-20241022": (0.003, 0.015),
    "claude-3-5-haiku-20241022": (0.0008, 0.004),
    "gpt-4o": (0.0025, 0.010),
    "gpt-4o-mini": (0.00015, 0.0006),
    "gemini-3.1-flash-lite-preview": (0.00025, 0.0015),
    "gemini-3.1-flash-lite": (0.00025, 0.0015),
    "gemini-2.5-flash-lite": (0.00010, 0.0004),
    "gemini-2.5-flash": (0.00030, 0.0025),
    "gemini-2.5-pro": (0.00125, 0.010),
    "gemini-3-flash-preview": (0.00050, 0.0030),
    "gemini-3.5-flash-lite": (0.00030, 0.0025),
    "gemini-3.5-flash": (0.00050, 0.0030),
    "gemini-4-hydrogen": (0.00150, 0.0075),
    "gemini-2.0-flash": (0.00010, 0.0004),
    "fake": (0.0, 0.0),
}


def estimate_cost_usd(
    tokens: int,
    model_id: str,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
) -> float:
    """Estimate USD cost for a model call from input/output token counts."""
    in_rate, out_rate = MODEL_RATES_PER_1K.get(model_id, (0.003, 0.012))
    if input_tokens is not None and output_tokens is not None:
        return round((input_tokens / 1000.0) * in_rate + (output_tokens / 1000.0) * out_rate, 6)
    blended = (in_rate + out_rate) / 2.0
    return round((tokens / 1000.0) * blended, 6)


__all__ = ["MODEL_RATES_PER_1K", "estimate_cost_usd"]
