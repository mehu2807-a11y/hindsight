"""Per-run budgets for tokens, cost in USD, and wall-clock time."""

from __future__ import annotations

import time


class Budget:
    def __init__(self, tokens: int, cost_usd: float, wall_clock_seconds: int):
        self.tokens = tokens
        self.cost_usd = cost_usd
        self.wall_clock_seconds = wall_clock_seconds
        self.started_at: float | None = None

    def start(self) -> None:
        self.started_at = time.time()

    def exhaustion_reason(self, used_tokens: int, used_cost: float) -> str | None:
        if used_tokens >= self.tokens:
            return f"token_budget_exhausted ({used_tokens} >= {self.tokens})"
        if used_cost >= self.cost_usd:
            return f"cost_budget_exhausted (${used_cost:.4f} >= ${self.cost_usd:.4f})"
        if (
            self.started_at is not None
            and (time.time() - self.started_at) >= self.wall_clock_seconds
        ):
            return f"wall_clock_budget_exhausted ({self.wall_clock_seconds}s)"
        return None

    def exhausted(self, used_tokens: int, used_cost: float) -> bool:
        return self.exhaustion_reason(used_tokens, used_cost) is not None


__all__ = ["Budget"]
