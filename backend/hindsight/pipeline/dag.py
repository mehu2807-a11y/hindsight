"""Pipeline DAG loader placeholder (completed in Step 4 with configs/pipelines/*.yaml)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DagNode:
    name: str
    after: tuple[str, ...] = ()
    fan_out: str | None = None
    params: dict[str, object] = field(default_factory=dict)


__all__ = ["DagNode"]
