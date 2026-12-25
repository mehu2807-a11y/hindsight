"""Registered pipeline step modules."""

from __future__ import annotations

from hindsight.pipeline.steps import case_view  # noqa: F401


def register_all_steps() -> None:
    """Ensure all built-in step modules are imported into the registry."""
    from hindsight.pipeline.steps import case_view as _cv  # noqa: F401


__all__ = ["register_all_steps"]
