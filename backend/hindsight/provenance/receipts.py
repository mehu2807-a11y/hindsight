"""Content-addressed step keys and verifiable provenance receipts."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel, Field

from hindsight.llm.adapters import documented_cutoff_for_model
from hindsight.llm.gateway import ModelMismatchError


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def step_content_key(
    *,
    step_name: str,
    step_version: str,
    inp: Any,
    config_sha256: str,
    prompt_sha256: str = "",
    model_requested: str = "",
) -> str:
    """Content-addressed key excluding run_id so identical runs share cache hits."""
    payload = {
        "step_name": step_name,
        "step_version": str(step_version),
        "input": inp,
        "config_sha256": config_sha256,
        "prompt_sha256": prompt_sha256,
        "model_requested": model_requested,
    }
    return _sha256(canonical_json(payload))


class ProvenanceReceipt(BaseModel):
    step_name: str
    step_version: str
    step_key: str
    as_of: str
    config_sha256: str = ""
    prompt_sha256: str = ""
    model_requested: str = ""
    model_served: str = ""
    documented_cutoff: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    tokens: int = 0
    cost_usd: float = 0.0
    cache_hit: bool = False
    receipt_hash: str = ""


def _compute_receipt_hash(receipt: ProvenanceReceipt) -> str:
    body = receipt.model_dump(exclude={"receipt_hash"})
    return _sha256(canonical_json(body))


def build_receipt(
    *,
    step_name: str,
    step_version: str,
    step_key: str,
    as_of: str,
    config_sha256: str = "",
    prompt_sha256: str = "",
    model_requested: str = "",
    model_served: str = "",
    evidence_ids: list[str] | None = None,
    tokens: int = 0,
    cost_usd: float = 0.0,
    cache_hit: bool = False,
    enforce_model_match: bool = True,
) -> ProvenanceReceipt:
    """Construct a signed SHA-256 provenance receipt and fail on served-model mismatch."""
    req = model_requested.removeprefix("models/").strip()
    srv = model_served.removeprefix("models/").strip()
    if enforce_model_match and req and srv and req != srv:
        raise ModelMismatchError(
            f"Served model mismatch in step {step_name!r}: requested={req!r}, served={srv!r}"
        )
    cutoff = documented_cutoff_for_model(srv or req, fallback="") if (srv or req) else ""
    base = ProvenanceReceipt(
        step_name=step_name,
        step_version=str(step_version),
        step_key=step_key,
        as_of=as_of,
        config_sha256=config_sha256,
        prompt_sha256=prompt_sha256,
        model_requested=req,
        model_served=srv,
        documented_cutoff=cutoff,
        evidence_ids=sorted({str(e) for e in (evidence_ids or []) if e}),
        tokens=int(tokens),
        cost_usd=float(cost_usd),
        cache_hit=bool(cache_hit),
    )
    return base.model_copy(update={"receipt_hash": _compute_receipt_hash(base)})


def verify_receipt_hash(receipt: ProvenanceReceipt | dict[str, Any]) -> bool:
    obj = (
        receipt
        if isinstance(receipt, ProvenanceReceipt)
        else ProvenanceReceipt.model_validate(receipt)
    )
    return bool(obj.receipt_hash) and obj.receipt_hash == _compute_receipt_hash(obj)


__all__ = [
    "ProvenanceReceipt",
    "build_receipt",
    "canonical_json",
    "step_content_key",
    "verify_receipt_hash",
]
