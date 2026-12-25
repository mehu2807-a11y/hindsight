"""Registered pipeline step modules."""

from __future__ import annotations

from hindsight.pipeline.steps import (  # noqa: F401
    advocate,
    case_view,
    falsify,
    judge,
    label,
    lessons,
    literature,
    mechanism,
    miner,
    rank,
    skeptic,
    stage_a_filter,
    triage,
    verify,
    write,
)


def register_all_steps() -> None:
    """Ensure all built-in step modules are imported into the registry."""
    _ = (
        advocate,
        case_view,
        falsify,
        judge,
        label,
        lessons,
        literature,
        mechanism,
        miner,
        rank,
        skeptic,
        stage_a_filter,
        triage,
        verify,
        write,
    )


__all__ = ["register_all_steps"]
