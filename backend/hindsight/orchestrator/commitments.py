"""Binding predictions: fixed-menu Commitment schema, hashing, grading, and verdict capping."""

from __future__ import annotations

import hashlib
import json
import pathlib
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, Field, model_validator

COMMITMENTS_CONFIG_PATH = (
    pathlib.Path(__file__).resolve().parents[3] / "configs" / "commitments.yaml"
)

VERDICT_RANK: dict[str, int] = {
    "INVESTIGATE": 3,
    "MONITOR": 2,
    "NEEDS_HUMAN": 2,
    "DISMISS": 1,
}

_MENU_CACHE: dict[str, tuple[str, dict[str, Any]]] = {}


def load_commitment_menu(path: str | pathlib.Path | None = None) -> dict[str, Any]:
    """Load configs/commitments.yaml (cached by path + raw content SHA-256)."""
    p = pathlib.Path(path) if path is not None else COMMITMENTS_CONFIG_PATH
    raw = p.read_text(encoding="utf-8")
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    key = str(p.resolve())
    cached = _MENU_CACHE.get(key)
    if cached and cached[0] == digest:
        return cached[1]
    data = yaml.safe_load(raw)
    if not isinstance(data, dict) or "tests" not in data:
        raise ValueError(f"Invalid commitments menu YAML at {p}")
    data = {**data, "_sha256": digest}
    _MENU_CACHE[key] = (digest, data)
    return data


def commitments_menu_sha256(path: str | pathlib.Path | None = None) -> str:
    return str(load_commitment_menu(path).get("_sha256", ""))


def _value_matches(actual: Any, allowed: Any) -> bool:
    if isinstance(allowed, bool) or isinstance(actual, bool):
        return type(actual) is bool and type(allowed) is bool and actual is allowed
    if isinstance(allowed, (int, float)) and isinstance(actual, (int, float)):
        return abs(float(actual) - float(allowed)) <= 1e-9
    return bool(actual == allowed)


def validate_commitment_fields(
    *,
    test_name: str,
    field: str,
    op: str,
    value: Any,
    cap: str,
    menu: dict[str, Any] | None = None,
) -> None:
    """Reject any commitment whose (test_name, field, op, value, cap) is outside the menu."""
    cfg = menu or load_commitment_menu()
    caps = list(cfg.get("caps") or ["MONITOR", "DISMISS"])
    if cap not in caps:
        raise ValueError(f"Commitment cap {cap!r} not in allowed caps {caps}")
    tests = cfg.get("tests") or {}
    if test_name not in tests:
        raise ValueError(f"Commitment test_name {test_name!r} not in menu {sorted(tests)}")
    allowed_entries = tests[test_name].get("allowed") or []
    for entry in allowed_entries:
        if entry.get("field") == field and entry.get("op") == op:
            if any(_value_matches(value, av) for av in (entry.get("values") or [])):
                return
    raise ValueError(
        f"Commitment ({test_name}, field={field!r}, op={op!r}, value={value!r}) "
        "is outside configs/commitments.yaml menu."
    )


class Commitment(BaseModel):
    test_name: str
    params: dict[str, Any] = Field(default_factory=dict)
    field: str
    op: Literal["<", "<=", ">", ">=", "==", "!="]
    value: float | bool | int
    cap: Literal["MONITOR", "DISMISS"] = "MONITOR"
    rationale: str = ""

    @model_validator(mode="after")
    def _validate_against_menu(self) -> Commitment:
        validate_commitment_fields(
            test_name=self.test_name,
            field=self.field,
            op=self.op,
            value=self.value,
            cap=self.cap,
        )
        return self


def commitment_sha256(commitment: Commitment | dict[str, Any]) -> str:
    payload = (
        commitment.model_dump()
        if isinstance(commitment, Commitment)
        else dict(commitment)
    )
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def default_commitment_for_test(
    test_name: str,
    *,
    params: dict[str, Any] | None = None,
    rationale: str = "protocol_default_rule",
    menu: dict[str, Any] | None = None,
) -> Commitment:
    cfg = menu or load_commitment_menu()
    spec = (cfg.get("tests") or {}).get(test_name)
    if not isinstance(spec, dict) or "default_rule" not in spec:
        raise ValueError(f"No default commitment rule for test {test_name!r}")
    dr = spec["default_rule"]
    return Commitment(
        test_name=test_name,
        params=dict(params or {}),
        field=str(dr["field"]),
        op=dr["op"],
        value=dr["value"],
        cap=dr["cap"],
        rationale=rationale,
    )


def format_menu_for_prompt(menu: dict[str, Any] | None = None) -> str:
    cfg = menu or load_commitment_menu()
    parts: list[str] = []
    for tname, spec in (cfg.get("tests") or {}).items():
        rules = [
            f"{e['field']} {e['op']} {e['values']}"
            for e in (spec.get("allowed") or [])
        ]
        parts.append(f"{tname}: " + "; ".join(rules))
    return " | ".join(parts)


def _compare(observed: Any, op: str, expected: Any) -> bool:
    if isinstance(expected, bool):
        if not isinstance(observed, bool):
            return False
        if op == "==":
            return observed is expected
        if op == "!=":
            return observed is not expected
        return False
    if isinstance(observed, bool) or not isinstance(observed, (int, float)):
        return False
    lhs = float(observed)
    rhs = float(expected)
    if op == "<":
        return lhs < rhs
    if op == "<=":
        return lhs <= rhs
    if op == ">":
        return lhs > rhs
    if op == ">=":
        return lhs >= rhs
    if op == "==":
        return abs(lhs - rhs) <= 1e-9
    if op == "!=":
        return abs(lhs - rhs) > 1e-9
    return False


def evaluate_commitment(
    commitment: Commitment | dict[str, Any],
    test_result: dict[str, Any] | None,
) -> dict[str, Any]:
    """Deterministically grade a commitment as FAILED, SURVIVED, or NOT_EVALUABLE."""
    comm = (
        commitment
        if isinstance(commitment, Commitment)
        else Commitment.model_validate(commitment)
    )
    c_hash = commitment_sha256(comm)
    if not isinstance(test_result, dict):
        return {
            "commitment": comm.model_dump(),
            "commitment_sha256": c_hash,
            "status": "NOT_EVALUABLE",
            "observed": None,
            "reason": "missing_test_result",
            "test_evidence_id": "",
        }
    t_status = str(test_result.get("status") or "").upper()
    t_eid = str(test_result.get("evidence_id") or "")
    if t_status == "NOT_EVALUABLE":
        return {
            "commitment": comm.model_dump(),
            "commitment_sha256": c_hash,
            "status": "NOT_EVALUABLE",
            "observed": None,
            "reason": str(test_result.get("not_evaluable_reason") or "test_not_evaluable"),
            "test_evidence_id": t_eid,
        }
    observed = test_result.get(comm.field)
    if observed is None:
        return {
            "commitment": comm.model_dump(),
            "commitment_sha256": c_hash,
            "status": "NOT_EVALUABLE",
            "observed": None,
            "reason": f"field_{comm.field}_missing_or_null",
            "test_evidence_id": t_eid,
        }
    artefact_triggered = _compare(observed, comm.op, comm.value)
    return {
        "commitment": comm.model_dump(),
        "commitment_sha256": c_hash,
        "status": "FAILED" if artefact_triggered else "SURVIVED",
        "observed": observed,
        "reason": (
            f"artefact_rule_triggered: {comm.field}={observed} {comm.op} {comm.value}"
            if artefact_triggered
            else f"survived_rule: not ({comm.field}={observed} {comm.op} {comm.value})"
        ),
        "test_evidence_id": t_eid,
    }


def enforce_commitments(
    verdict_raw: str,
    evaluations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Cap Judge verdict to the strictest failed commitment cap; never raise a verdict."""
    raw = str(verdict_raw or "").strip().upper()
    failed = [e for e in evaluations if str(e.get("status") or "").upper() == "FAILED"]
    if raw not in VERDICT_RANK or not failed:
        return {
            "verdict_raw": raw,
            "verdict_enforced": raw,
            "override_attempt": False,
            "enforced_cap": None,
            "failed_commitment_hashes": [str(e.get("commitment_sha256", "")) for e in failed],
        }
    caps = [str((e.get("commitment") or {}).get("cap") or "MONITOR").upper() for e in failed]
    strictest_cap = min(caps, key=lambda c: VERDICT_RANK.get(c, 99))
    raw_rank = VERDICT_RANK[raw]
    cap_rank = VERDICT_RANK.get(strictest_cap, raw_rank)
    if raw_rank > cap_rank:
        return {
            "verdict_raw": raw,
            "verdict_enforced": strictest_cap,
            "override_attempt": True,
            "enforced_cap": strictest_cap,
            "failed_commitment_hashes": [str(e.get("commitment_sha256", "")) for e in failed],
        }
    return {
        "verdict_raw": raw,
        "verdict_enforced": raw,
        "override_attempt": False,
        "enforced_cap": strictest_cap,
        "failed_commitment_hashes": [str(e.get("commitment_sha256", "")) for e in failed],
    }


__all__ = [
    "COMMITMENTS_CONFIG_PATH",
    "Commitment",
    "VERDICT_RANK",
    "commitment_sha256",
    "commitments_menu_sha256",
    "default_commitment_for_test",
    "enforce_commitments",
    "evaluate_commitment",
    "format_menu_for_prompt",
    "load_commitment_menu",
    "validate_commitment_fields",
]
