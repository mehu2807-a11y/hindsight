"""Sealed predictions: write predictions.json, compute SHA-256, verify integrity."""

from __future__ import annotations

import hashlib
import json
import pathlib
from datetime import date
from typing import Any


def write_predictions(
    path: str | pathlib.Path,
    predictions: list[dict[str, Any]],
    as_of: str | None = None,
) -> dict[str, str]:
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "sealed_date": date.today().isoformat(),
        "as_of": as_of or date.today().isoformat(),
        "disclaimer": "These cannot be evaluated until future label changes occur.",
        "predictions": predictions,
    }
    text = json.dumps(payload, indent=2, sort_keys=True)
    p.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    sig_path = p.with_suffix(".sha256")
    sig_path.write_text(f"{digest}  {p.name}\n", encoding="utf-8")
    return {"sha256": digest, "path": str(p), "sha256_file": str(sig_path)}


def verify_predictions(path: str | pathlib.Path, expected_sha256: str) -> bool:
    p = pathlib.Path(path)
    if not p.exists():
        return False
    digest = hashlib.sha256(p.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    return digest == expected_sha256


def manifest_entry(digest: str, commit: str, model_ids: list[str], tag: str = "") -> dict[str, Any]:
    return {
        "ledger_sha256": digest,
        "git_commit": commit,
        "git_tag": tag,
        "model_ids": model_ids,
        "note": "Sealed predictions cannot be evaluated yet.",
    }


__all__ = ["write_predictions", "verify_predictions", "manifest_entry"]
