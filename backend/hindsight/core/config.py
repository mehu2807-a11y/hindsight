"""Single-source-of-truth loader and SHA-256 verifier for configs/final.yaml."""

from __future__ import annotations

import pathlib
import re
from dataclasses import dataclass
from typing import Any

import yaml  # type: ignore[import-untyped]

from hindsight.core.hashing import sha256_bytes

_AMENDMENT_SHA_RE = re.compile(
    r"\*\*SHA-256:\*\*\s*`([0-9a-fA-F]{64})`",
)


@dataclass(frozen=True)
class LoadedConfig:
    path: pathlib.Path
    sha256: str
    data: dict[str, Any]

    def replay_kwargs(self) -> dict[str, Any]:
        """Map final.yaml settings directly onto ReplayConfig keyword arguments."""
        sa = self.data.get("stage_a") or {}
        sb = self.data.get("stage_b") or {}
        roles_raw = sa.get("drug_roles") or ("PS", "SS")
        return {
            "alert_budget_k": int(self.data.get("alert_budget_k", 10)),
            "lag_days": int(self.data.get("lag_days", 90)),
            "candidate_rule": str(sa.get("candidate_rule", "union")),
            "a_min": int(sa.get("a_min", 3)),
            "ic025_threshold": float(sa.get("ic025_threshold", 0.0)),
            "prr_threshold": float(sa.get("prr_threshold", 2.0)),
            "triage_pool_size": int(sa.get("triage_pool_size", 50)),
            "drug_roles": tuple(str(r).upper() for r in roles_raw),
            "cusum_h": float(sa.get("cusum_h", 4.0)),
            "priority_order": str(sa.get("priority_order", "ic025_then_a")),
            "enable_stage_a_filters": bool(sa.get("enable_filters", True)),
            "indication_overlap_max": float(sa.get("indication_overlap_max", 0.35)),
            "debate_rounds": int(sb.get("debate_rounds", 1)),
            "max_abstracts": int(sb.get("max_abstracts", 5)),
            "skeptic_severity_threshold": int(sb.get("skeptic_severity_threshold", 2)),
            "judge_mode": str(sb.get("judge_mode", "free")),
            "judge_samples": int(sb.get("judge_samples", 1)),
            "judge_temperature": float(sb.get("judge_temperature", 0.0)),
        }

    def eval_replay_overrides(self) -> dict[str, Any]:
        """Return ReplayConfig kwargs excluding fields passed directly from EvalConfig."""
        kw = self.replay_kwargs()
        kw.pop("alert_budget_k", None)
        kw.pop("lag_days", None)
        return kw


def load_final_config(path: str | pathlib.Path) -> LoadedConfig:
    cfg_path = pathlib.Path(path).resolve()
    if not cfg_path.exists():
        raise FileNotFoundError(f"Config file not found: {cfg_path}")
    raw = cfg_path.read_bytes()
    parsed = yaml.safe_load(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"Config YAML must be a mapping: {cfg_path}")
    return LoadedConfig(path=cfg_path, sha256=sha256_bytes(raw), data=parsed)


def parse_protocol_amendment_sha256(amendment_path: str | pathlib.Path) -> str | None:
    p = pathlib.Path(amendment_path)
    if not p.exists():
        return None
    m = _AMENDMENT_SHA_RE.search(p.read_text(encoding="utf-8"))
    return m.group(1).lower() if m else None


def verify_config_hash(
    config_sha256: str, amendment_path: str | pathlib.Path
) -> tuple[bool, str]:
    expected = parse_protocol_amendment_sha256(amendment_path)
    if not expected:
        return False, f"No frozen config SHA-256 found in {amendment_path}"
    actual = config_sha256.strip().lower()
    if actual != expected:
        return (
            False,
            f"Config SHA-256 mismatch: got {actual}, PROTOCOL_AMENDMENT expects {expected}",
        )
    return True, ""


def calibrator_sha256_if_present(path: str | pathlib.Path) -> str | None:
    p = pathlib.Path(path)
    if not p.exists() or not p.is_file():
        return None
    return sha256_bytes(p.read_bytes())


def check_settings_match_final_config(
    cfg_data: dict[str, Any], settings_obj: Any
) -> list[str]:
    """Return mismatch descriptions when settings and configs/final.yaml name different models."""
    sb_models = dict(((cfg_data.get("stage_b") or {}).get("models")) or {})
    mismatches: list[str] = []
    for role in (
        "triage",
        "label",
        "literature",
        "skeptic",
        "mechanism",
        "advocate",
        "judge",
        "writer",
    ):
        cfg_model = str(sb_models.get(role) or "").strip()
        if not cfg_model:
            continue
        _, set_model, _ = settings_obj.model_for_role(role)
        set_clean = str(set_model or "").strip()
        if set_clean and set_clean != cfg_model:
            mismatches.append(f"{role}: settings={set_clean!r} != final.yaml={cfg_model!r}")
    return mismatches


__all__ = [
    "LoadedConfig",
    "calibrator_sha256_if_present",
    "check_settings_match_final_config",
    "load_final_config",
    "parse_protocol_amendment_sha256",
    "verify_config_hash",
]
