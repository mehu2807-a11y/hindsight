"""Tests for content-addressed step keys and provenance receipts."""

from __future__ import annotations

import pytest

from hindsight.llm.gateway import ModelMismatchError
from hindsight.provenance.receipts import (
    build_receipt,
    step_content_key,
    verify_receipt_hash,
)


def test_step_content_key_excludes_run_id_and_tracks_version_config_prompt_model() -> None:
    k1 = step_content_key(
        step_name="skeptic",
        step_version="2",
        inp={"drug": "A", "event": "syncope"},
        config_sha256="cfg1",
        prompt_sha256="p1",
        model_requested="gemini-4-hydrogen",
    )
    # Identical payload with different key order yields identical hash
    k2 = step_content_key(
        step_name="skeptic",
        step_version="2",
        inp={"event": "syncope", "drug": "A"},
        config_sha256="cfg1",
        prompt_sha256="p1",
        model_requested="gemini-4-hydrogen",
    )
    assert k1 == k2

    # Any change to version, config, prompt, or model changes the key
    assert (
        step_content_key(
            step_name="skeptic",
            step_version="3",
            inp={"drug": "A", "event": "syncope"},
            config_sha256="cfg1",
            prompt_sha256="p1",
            model_requested="gemini-4-hydrogen",
        )
        != k1
    )
    assert (
        step_content_key(
            step_name="skeptic",
            step_version="2",
            inp={"drug": "A", "event": "syncope"},
            config_sha256="cfg2",
            prompt_sha256="p1",
            model_requested="gemini-4-hydrogen",
        )
        != k1
    )
    assert (
        step_content_key(
            step_name="skeptic",
            step_version="2",
            inp={"drug": "A", "event": "syncope"},
            config_sha256="cfg1",
            prompt_sha256="p2",
            model_requested="gemini-4-hydrogen",
        )
        != k1
    )
    assert (
        step_content_key(
            step_name="skeptic",
            step_version="2",
            inp={"drug": "A", "event": "syncope"},
            config_sha256="cfg1",
            prompt_sha256="p1",
            model_requested="gemini-3.5-flash-lite",
        )
        != k1
    )


def test_build_receipt_records_cutoff_and_rejects_model_mismatch() -> None:
    rcp = build_receipt(
        step_name="judge",
        step_version="2",
        step_key="sk1",
        as_of="2019-06-30",
        config_sha256="cfg1",
        prompt_sha256="p1",
        model_requested="gemini-4-hydrogen",
        model_served="gemini-4-hydrogen",
        evidence_ids=["e2", "e1"],
        tokens=120,
        cost_usd=0.001,
        cache_hit=True,
    )
    assert rcp.documented_cutoff == "2026-03-31"
    assert rcp.evidence_ids == ["e1", "e2"]
    assert verify_receipt_hash(rcp) is True

    tampered = rcp.model_copy(update={"tokens": 999})
    assert verify_receipt_hash(tampered) is False

    with pytest.raises(ModelMismatchError, match="mismatch"):
        build_receipt(
            step_name="judge",
            step_version="2",
            step_key="sk1",
            as_of="2019-06-30",
            model_requested="gemini-2.5-flash",
            model_served="gemini-3.5-flash-lite",
        )
