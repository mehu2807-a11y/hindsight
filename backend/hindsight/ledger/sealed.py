"""Sealed predictions: write predictions.json, compute SHA-256, verify integrity."""

from __future__ import annotations

import hashlib
import json
import pathlib
from datetime import date
from typing import Any

from hindsight.provenance.merkle import (
    compute_merkle_root,
    merkle_proof,
    receipt_leaf_hash,
    verify_merkle_proof,
)


def write_predictions(
    path: str | pathlib.Path,
    predictions: list[dict[str, Any]],
    as_of: str | None = None,
    *,
    receipts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    leaf_sources = receipts if receipts is not None else predictions
    leaves = [receipt_leaf_hash(item) for item in leaf_sources]
    merkle_root = compute_merkle_root(leaves)
    payload = {
        "sealed_date": date.today().isoformat(),
        "as_of": as_of or date.today().isoformat(),
        "disclaimer": "These cannot be evaluated until future label changes occur.",
        "merkle_root": merkle_root,
        "leaf_count": len(leaves),
        "predictions": predictions,
    }
    text = json.dumps(payload, indent=2, sort_keys=True)
    with p.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    sig_path = p.with_suffix(".sha256")
    with sig_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(f"{digest}  {p.name}\n")
    proofs = [merkle_proof(leaves, i) for i in range(len(leaves))] if leaves else []
    return {
        "sha256": digest,
        "merkle_root": merkle_root,
        "leaf_count": len(leaves),
        "proofs": proofs,
        "path": str(p),
        "sha256_file": str(sig_path),
    }


def verify_dossier_against_ledger(
    dossier: dict[str, Any],
    proof: list[dict[str, str]],
    expected_root: str,
) -> bool:
    return verify_merkle_proof(receipt_leaf_hash(dossier), proof, expected_root)


def verify_predictions(path: str | pathlib.Path, expected_sha256: str) -> bool:
    p = pathlib.Path(path)
    if not p.exists():
        return False
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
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
