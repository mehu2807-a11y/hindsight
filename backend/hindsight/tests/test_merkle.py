"""Tests for Merkle tree roots, inclusion proofs, sealed ledger, and bundle verification."""

from __future__ import annotations

import pathlib

from hindsight.eval.bundle import export_evidence_bundle, verify_evidence_bundle
from hindsight.gateway.time_lock import TimeLockGateway
from hindsight.ledger.sealed import verify_dossier_against_ledger, write_predictions
from hindsight.provenance.merkle import (
    compute_merkle_root,
    merkle_proof,
    receipt_leaf_hash,
    verify_merkle_proof,
)


def test_merkle_root_and_proofs_across_sizes() -> None:
    empty_root = compute_merkle_root([])
    assert len(empty_root) == 64

    for n in (1, 2, 3, 4, 7):
        leaves = [receipt_leaf_hash({"idx": i, "drug": f"D{i}"}) for i in range(n)]
        root = compute_merkle_root(leaves)
        assert root == compute_merkle_root(list(leaves))
        for i, lh in enumerate(leaves):
            proof = merkle_proof(leaves, i)
            assert verify_merkle_proof(lh, proof, root) is True
            assert verify_merkle_proof(lh + "x", proof, root) is False
            assert verify_merkle_proof(lh, proof, "0" * 64) is False


def test_sealed_ledger_and_bundle_merkle_verification(tmp_path: pathlib.Path) -> None:
    preds = [
        {"dossier_id": "d1", "drug": "DRUGA", "event": "syncope", "decision": "INVESTIGATE"},
        {"dossier_id": "d2", "drug": "DRUGB", "event": "rash", "decision": "MONITOR"},
        {"dossier_id": "d3", "drug": "DRUGC", "event": "sepsis", "decision": "INVESTIGATE"},
    ]
    out = write_predictions(tmp_path / "predictions.json", preds, as_of="2026-09-30")
    root = str(out["merkle_root"])
    proofs = out["proofs"]
    assert verify_dossier_against_ledger(preds[1], proofs[1], root) is True
    tampered = {**preds[1], "decision": "DISMISS"}
    assert verify_dossier_against_ledger(tampered, proofs[1], root) is False

    gw = TimeLockGateway(str(tmp_path / "gw.db"))
    eid = gw.store_computed_evidence("r1", "miner", "stats:DRUGB:rash", "2026-09-30", {"a": 5})
    dos = {**preds[1], "run_id": "r1", "as_of": "2026-09-30", "evidence_ids": [eid]}
    leaves = [receipt_leaf_hash(p) for p in preds]
    zip_path = tmp_path / "d2_bundle.zip"
    export_evidence_bundle(
        dos,
        gw,
        model_calls=[],
        out_path=zip_path,
        ledger_leaves=leaves,
        ledger_index=1,
    )
    gw.close()

    ok = verify_evidence_bundle(zip_path, expected_merkle_root=root)
    assert ok["valid"] is True
    assert ok["merkle_root"] == root

    bad = verify_evidence_bundle(zip_path, expected_merkle_root="f" * 64)
    assert bad["valid"] is False
    assert any("merkle_root" in e for e in bad["errors"])
