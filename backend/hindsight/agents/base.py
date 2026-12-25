"""Base agent: versioned prompt, Pydantic validation, injection defence, and Verifier repair."""

from __future__ import annotations

import json
import logging
import pathlib
from abc import ABC, abstractmethod
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from hindsight.agents.compact import EvidenceAliasTable, slim_json_schema
from hindsight.llm.gateway import ModelCall, ModelGateway
from hindsight.verifier.check import Verifier, VerifyResult

logger = logging.getLogger("hindsight.agents")

T = TypeVar("T", bound=BaseModel)

_PROMPTS_DIR = pathlib.Path(__file__).resolve().parent / "prompts"


class AgentOutput(BaseModel):
    agent: str
    version: str
    as_of: str
    evidence_ids: list[str] = []
    claims: list[dict[str, Any]] = []


class Agent(ABC, Generic[T]):
    name: str = "agent"
    version: str = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        schema: type[T],
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        self.model_gateway = model_gateway
        self.schema = schema
        self._explicit_model_id = model_id
        self.adapter_override = adapter_override
        self.last_call: ModelCall | None = None
        self.last_verify: VerifyResult | None = None

    def system_prompt(self) -> str:
        path = _PROMPTS_DIR / f"{self.name}.{self.version}.md"
        if path.exists():
            return path.read_text(encoding="utf-8")
        return (
            f"You are the {self.name} agent ({self.version}) in Hindsight. Return valid JSON only."
        )

    @abstractmethod
    def prompt(self, **kwargs: Any) -> str: ...

    @abstractmethod
    def build_inputs(self, **kwargs: Any) -> dict[str, Any]: ...

    def extract_claims(self, parsed: T, inputs: dict[str, Any]) -> list[dict[str, Any]]:
        """Extract verifiable claims from output. Subclasses override for field checks."""
        return []

    def drop_unverified_claims(self, parsed: T, dropped: list[dict[str, Any]]) -> T:
        """Drop unverified claims after second Verifier failure. Subclasses override."""
        return parsed

    def _model_id(self) -> str:
        if self._explicit_model_id:
            return self._explicit_model_id
        return str(getattr(self.model_gateway.adapter, "model_id", "claude-sonnet-4-20250514"))

    def _parse_call(self, call: ModelCall) -> T:
        if call.error:
            raise RuntimeError(f"agent {self.name} LLM call failed: {call.error}")
        raw_text = ""
        if isinstance(call.output, dict):
            raw_text = str(call.output.get("text") or json.dumps(call.output))
        else:
            raw_text = str(call.output or "{}")
        return self.schema.model_validate_json(raw_text)

    def build_aliases(self, inputs: dict[str, Any]) -> EvidenceAliasTable | None:
        """Optionally register short E# aliases for 64-char SHA-256 IDs in prompts."""
        return None

    def _expand_aliases(self, parsed: T, aliases: EvidenceAliasTable | None) -> T:
        if aliases is None or len(aliases) == 0:
            return parsed
        expanded = aliases.expand_structure(parsed.model_dump())
        return self.schema.model_validate(expanded)

    def run(
        self,
        verifier: Verifier | None = None,
        run_id: str = "",
        **kwargs: Any,
    ) -> T:
        inputs = self.build_inputs(**kwargs)
        aliases = self.build_aliases(inputs)
        prompt_inputs = {**inputs, "_aliases": aliases} if aliases is not None else inputs
        text = self.prompt(**prompt_inputs)
        as_of = str(inputs.get("as_of", ""))
        params = {
            "system": self.system_prompt() + "\nBe concise: keep free-text fields <= 25 words.",
            "temperature": 0.0,
            "max_tokens": 1024,
        }
        raw_schema = self.schema.model_json_schema()
        slim_schema = slim_json_schema(raw_schema) or raw_schema

        call = self.model_gateway.structured(
            prompt=text,
            model_id=self._model_id(),
            schema=slim_schema,
            as_of=as_of,
            parameters=params,
            pydantic_model=self.schema,
            max_repairs=2,
            adapter_override=self.adapter_override,
        )
        self.last_call = call
        try:
            parsed = self._expand_aliases(self._parse_call(call), aliases)
        except (ValidationError, RuntimeError) as exc:
            logger.warning("agent %s failed: %s", self.name, exc)
            raise

        if verifier is None:
            return parsed

        claims = self.extract_claims(parsed, inputs)
        if not claims:
            self.last_verify = VerifyResult(passed=True)
            return parsed

        v1 = verifier.verify_claims(run_id, as_of, claims)
        if v1.passed:
            self.last_verify = v1
            return parsed

        # Trigger one repair attempt with failure list
        repair_prompt = (
            f"{text}\n\n"
            f"VERIFIER REJECTED PREVIOUS CLAIMS:\n"
            + "\n".join(f"- {f}" for f in v1.failures)
            + "\nFix using ONLY provided evidence IDs and verbatim quotes."
        )
        repair_call = self.model_gateway.structured(
            prompt=repair_prompt,
            model_id=self._model_id(),
            schema=slim_schema,
            as_of=as_of,
            parameters=params,
            pydantic_model=self.schema,
            max_repairs=1,
            adapter_override=self.adapter_override,
        )
        self.last_call = repair_call
        try:
            repaired = self._expand_aliases(self._parse_call(repair_call), aliases)
            claims2 = self.extract_claims(repaired, inputs)
            v2 = verifier.verify_claims(run_id, as_of, claims2)
            self.last_verify = v2
            if v2.passed:
                return repaired
            logger.warning(
                "agent %s failed verification twice; dropping %d claims: %s",
                self.name,
                len(v2.dropped_claims),
                v2.failures,
            )
            return self.drop_unverified_claims(repaired, v2.dropped_claims)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "agent %s repair attempt failed (%s); dropping failed claims", self.name, exc
            )
            self.last_verify = v1
            return self.drop_unverified_claims(parsed, v1.dropped_claims)


__all__ = ["Agent", "AgentOutput"]
