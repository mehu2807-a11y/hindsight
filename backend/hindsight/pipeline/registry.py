"""Step registry: @step(name, version) decorator with typed Pydantic I/O reconstruction."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar, get_type_hints

from pydantic import BaseModel

from hindsight.pipeline.context import StepContext

FnT = TypeVar("FnT", bound=Callable[..., Any])


@dataclass(frozen=True)
class StepSpec:
    name: str
    version: str
    handler: Callable[[StepContext, Any], Any]
    input_model: type[BaseModel] | None = None
    output_model: type[BaseModel] | None = None

    def parse_input(self, raw_input: str | dict[str, Any] | BaseModel | None) -> Any:
        if self.input_model is None:
            if isinstance(raw_input, str):
                return json.loads(raw_input) if raw_input.strip() else {}
            return {} if raw_input is None else raw_input
        if isinstance(raw_input, self.input_model):
            return raw_input
        if isinstance(raw_input, str):
            payload = json.loads(raw_input) if raw_input.strip() else {}
            return self.input_model.model_validate(payload)
        return self.input_model.model_validate(raw_input or {})

    def execute(self, ctx: StepContext, raw_input: str | dict[str, Any] | BaseModel | None) -> Any:
        parsed = self.parse_input(raw_input)
        result = self.handler(ctx, parsed)
        if self.output_model is not None and isinstance(result, dict):
            return self.output_model.model_validate(result)
        return result


_REGISTRY: dict[str, StepSpec] = {}


def step(
    name: str,
    version: str = "1",
    *,
    input_model: type[BaseModel] | None = None,
    output_model: type[BaseModel] | None = None,
) -> Callable[[FnT], FnT]:
    """Register a pure pipeline step function addressable by name and version."""

    def _decorator(fn: FnT) -> FnT:
        in_mod = input_model
        out_mod = output_model
        if in_mod is None or out_mod is None:
            try:
                hints = get_type_hints(fn)
            except Exception:
                hints = {}
            params = list(hints.items())
            if in_mod is None:
                for pname, ptype in params:
                    if pname == "return":
                        continue
                    if isinstance(ptype, type) and issubclass(ptype, BaseModel):
                        in_mod = ptype
                        break
            if out_mod is None:
                ret = hints.get("return")
                if isinstance(ret, type) and issubclass(ret, BaseModel):
                    out_mod = ret
        _REGISTRY[name] = StepSpec(
            name=name,
            version=str(version),
            handler=fn,
            input_model=in_mod,
            output_model=out_mod,
        )
        return fn

    return _decorator


def get_step(name: str) -> StepSpec:
    if name not in _REGISTRY:
        raise KeyError(f"Step {name!r} is not registered (known: {sorted(_REGISTRY)})")
    return _REGISTRY[name]


def list_steps() -> list[StepSpec]:
    return [_REGISTRY[k] for k in sorted(_REGISTRY)]


def clear_registry() -> None:
    _REGISTRY.clear()


__all__ = ["StepSpec", "clear_registry", "get_step", "list_steps", "step"]
