"""Pipeline DAG loader over configs/pipelines/*.yaml with topological sorting."""

from __future__ import annotations

import pathlib
from dataclasses import dataclass, field
from typing import Any

import yaml  # type: ignore[import-untyped]

LLM_STEP_NAMES: frozenset[str] = frozenset(
    {"triage", "label", "literature", "mechanism", "skeptic", "advocate", "judge", "write"}
)

DEFAULT_PIPELINES_DIR = pathlib.Path(__file__).resolve().parents[3] / "configs" / "pipelines"


@dataclass(frozen=True)
class DagNode:
    name: str
    after: tuple[str, ...] = ()
    fan_out: str | None = None
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "after": list(self.after),
            "fan_out": self.fan_out,
            "params": dict(self.params),
        }


@dataclass(frozen=True)
class PipelineDAG:
    arm: str
    description: str
    nodes: tuple[DagNode, ...]

    def node(self, name: str) -> DagNode | None:
        for n in self.nodes:
            if n.name == name:
                return n
        return None

    def has_node(self, name: str) -> bool:
        return self.node(name) is not None

    def node_params(self, name: str) -> dict[str, Any]:
        n = self.node(name)
        return dict(n.params) if n is not None else {}

    def uses_llm(self) -> bool:
        for n in self.nodes:
            if n.name in LLM_STEP_NAMES and not bool(n.params.get("disabled")):
                return True
        return False

    def topological_order(self) -> list[DagNode]:
        """Return nodes sorted strictly after their declared dependencies."""
        by_name = {n.name: n for n in self.nodes}
        for n in self.nodes:
            for dep in n.after:
                if dep not in by_name:
                    raise ValueError(f"DAG {self.arm}: step {n.name!r} depends on unknown {dep!r}")
        indeg: dict[str, int] = {n.name: len(n.after) for n in self.nodes}
        children: dict[str, list[str]] = {n.name: [] for n in self.nodes}
        for n in self.nodes:
            for dep in n.after:
                children[dep].append(n.name)
        ready = [n.name for n in self.nodes if indeg[n.name] == 0]
        ordered: list[DagNode] = []
        while ready:
            cur = ready.pop(0)
            ordered.append(by_name[cur])
            for ch in children[cur]:
                indeg[ch] -= 1
                if indeg[ch] == 0:
                    ready.append(ch)
        if len(ordered) != len(self.nodes):
            raise ValueError(f"DAG {self.arm} contains a dependency cycle")
        return ordered

    def to_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "description": self.description,
            "uses_llm": self.uses_llm(),
            "steps": [n.to_dict() for n in self.topological_order()],
        }


def _parse_node(entry: Any) -> DagNode:
    if isinstance(entry, str):
        return DagNode(name=entry.strip())
    if isinstance(entry, dict) and len(entry) == 1:
        name, spec = next(iter(entry.items()))
        cfg = spec if isinstance(spec, dict) else {}
        after_raw = cfg.get("after") or []
        after_tuple: tuple[str, ...]
        if isinstance(after_raw, str):
            after_tuple = (after_raw,)
        else:
            after_tuple = tuple(str(x) for x in after_raw)
        fan_out_val = str(cfg["fan_out"]) if cfg.get("fan_out") else None
        params_val = dict(cfg.get("params") or {})
        return DagNode(
            name=str(name).strip(),
            after=after_tuple,
            fan_out=fan_out_val,
            params=params_val,
        )
    raise ValueError(f"Invalid DAG step entry: {entry!r}")


def load_pipeline_dag(arm: str, pipelines_dir: pathlib.Path | None = None) -> PipelineDAG:
    """Load and validate configs/pipelines/<ARM>.yaml."""
    base = pipelines_dir or DEFAULT_PIPELINES_DIR
    arm_up = arm.strip().upper()
    path = base / f"{arm_up}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"Pipeline DAG config not found for arm {arm_up!r}: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    nodes = tuple(_parse_node(item) for item in (raw.get("steps") or []))
    dag = PipelineDAG(
        arm=str(raw.get("arm") or arm_up).upper(),
        description=str(raw.get("description") or ""),
        nodes=nodes,
    )
    dag.topological_order()
    return dag


def list_pipeline_dags(pipelines_dir: pathlib.Path | None = None) -> list[PipelineDAG]:
    base = pipelines_dir or DEFAULT_PIPELINES_DIR
    if not base.exists():
        return []
    out: list[PipelineDAG] = []
    for p in sorted(base.glob("*.yaml")):
        out.append(load_pipeline_dag(p.stem, pipelines_dir=base))
    return out


__all__ = [
    "DEFAULT_PIPELINES_DIR",
    "DagNode",
    "LLM_STEP_NAMES",
    "PipelineDAG",
    "list_pipeline_dags",
    "load_pipeline_dag",
]
