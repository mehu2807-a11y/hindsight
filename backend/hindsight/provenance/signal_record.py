"""Export a dossier as a structured draft/reviewed signal record (JSON and Markdown).

This record is a research artifact for human pharmacovigilance review. It does not
claim GVP Module IX or 21 CFR Part 11 compliance.
"""

from __future__ import annotations

from typing import Any

from hindsight.provenance.merkle import compute_merkle_root

DRAFT_BANNER = "DRAFT, not reviewed"


def _collect_evidence_citations(
    dossier: dict[str, Any],
    gateway: Any | None,
) -> list[dict[str, Any]]:
    """Build cited evidence entries from gateway storage and embedded dossier quotes."""
    citations: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    eids = [str(e) for e in (dossier.get("evidence_ids") or []) if str(e).strip()]
    if gateway is not None and hasattr(gateway, "get_evidence"):
        for eid in eids:
            if eid in seen_ids:
                continue
            item = gateway.get_evidence(eid)
            if isinstance(item, dict):
                seen_ids.add(eid)
                citations.append(
                    {
                        "evidence_id": eid,
                        "source": str(item.get("source") or ""),
                        "source_date": item.get("source_date"),
                        "as_of": str(item.get("as_of") or dossier.get("as_of") or ""),
                        "content_hash": str(item.get("content_hash") or ""),
                        "excerpt": str(item.get("content") or "")[:300],
                    }
                )
    for eid in eids:
        if eid not in seen_ids:
            seen_ids.add(eid)
            citations.append(
                {
                    "evidence_id": eid,
                    "source": "",
                    "source_date": None,
                    "as_of": str(dossier.get("as_of") or ""),
                    "content_hash": "",
                    "excerpt": "",
                }
            )
    return citations


def _resolve_merkle_root(
    run_record: dict[str, Any] | None,
    steps: list[Any] | None,
) -> str:
    if isinstance(run_record, dict):
        res = run_record.get("result")
        if isinstance(res, dict) and str(res.get("merkle_root") or "").strip():
            return str(res["merkle_root"]).strip()
    if steps:
        hashes = [
            str(s.receipt_hash)
            for s in steps
            if getattr(s, "status", "") == "completed" and getattr(s, "receipt_hash", "")
        ]
        if hashes:
            return compute_merkle_root(hashes)
    return compute_merkle_root([])


def _derive_source_list(dossier: dict[str, Any], citations: list[dict[str, Any]]) -> list[str]:
    sources: set[str] = {"FAERS"}
    for cit in citations:
        src = str(cit.get("source") or "").strip()
        if src:
            sources.add(src)
    if isinstance(dossier.get("label"), dict) and dossier["label"]:
        sources.add("FDA_LABEL_HISTORY")
    if isinstance(dossier.get("literature"), dict) and dossier["literature"].get("evidence"):
        sources.add("PUBMED")
    return sorted(sources)


def build_signal_record(
    dossier: dict[str, Any],
    *,
    human_decisions: list[dict[str, Any]] | None = None,
    run_record: dict[str, Any] | None = None,
    steps: list[Any] | None = None,
    gateway: Any | None = None,
    detection_date: str | None = None,
    fallback_config_sha256: str = "",
) -> dict[str, Any]:
    """Assemble the canonical JSON signal record for one dossier."""
    decisions = list(human_decisions or [])
    latest = decisions[-1] if decisions else None
    citations = _collect_evidence_citations(dossier, gateway)
    raw_judge = dossier.get("judge")
    judge: dict[str, Any] = raw_judge if isinstance(raw_judge, dict) else {}
    as_of = str(dossier.get("as_of") or "")
    det_date = str(detection_date or as_of)
    config_sha = (
        str(run_record.get("config_sha256") or "")
        if isinstance(run_record, dict)
        else ""
    ) or fallback_config_sha256
    merkle_root = _resolve_merkle_root(run_record, steps)

    human_decision: str | None = None
    rationale: str | None = None
    reviewer: str | None = None
    closure_reason: str | None = None
    review_status = DRAFT_BANNER
    if latest is not None:
        final_dec = str(latest.get("final_decision") or "")
        agree_or_ov = str(latest.get("agree_or_override") or "")
        human_decision = f"{final_dec} ({agree_or_ov})" if agree_or_ov else final_dec
        rationale = str(latest.get("rationale") or "")
        reviewer = str(latest.get("reviewer_id") or "")
        closure_reason = rationale if final_dec in ("DISMISS", "MONITOR", "INVESTIGATE") else None
        review_status = "REVIEWED"

    return {
        "review_status": review_status,
        "draft_notice": DRAFT_BANNER if latest is None else None,
        "signal_id": str(dossier.get("dossier_id") or ""),
        "run_id": str(dossier.get("run_id") or ""),
        "drug": str(dossier.get("drug") or ""),
        "event": str(dossier.get("event") or ""),
        "detection_date": det_date,
        "as_of": as_of,
        "source": _derive_source_list(dossier, citations),
        "priority": dossier.get("priority_score"),
        "statistics": dossier.get("stats") or {},
        "evidence": citations,
        "tests_run": {
            "falsification_tests": list(dossier.get("falsification_tests") or []),
            "commitments": list(dossier.get("commitments") or []),
        },
        "ai_recommendation": {
            "decision": str(dossier.get("decision") or judge.get("decision") or ""),
            "verdict_raw": str(
                dossier.get("verdict_raw") or judge.get("verdict_raw") or dossier.get("decision")
                or ""
            ),
            "verdict_enforced": str(
                dossier.get("verdict_enforced")
                or judge.get("verdict_enforced")
                or dossier.get("decision")
                or ""
            ),
            "override_attempt": bool(
                dossier.get("override_attempt") or judge.get("override_attempt")
            ),
            "enforced_cap": dossier.get("enforced_cap") or judge.get("enforced_cap"),
            "confidence": str(dossier.get("confidence") or judge.get("confidence") or "low"),
            "reasons": list(judge.get("reasons") or []),
        },
        "human_decision": human_decision,
        "rationale": rationale,
        "reviewer": reviewer,
        "closure_reason": closure_reason,
        "decision_history": decisions,
        "config_sha256": config_sha,
        "merkle_root": merkle_root,
        "disclaimer": (
            "Research decision-support export. Signals are hypotheses, not causal findings. "
            "No regulatory compliance certification is claimed."
        ),
    }


def _fmt_tests_md(tests_run: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    fals = tests_run.get("falsification_tests") or []
    comms = tests_run.get("commitments") or []
    if not fals and not comms:
        return ["- None recorded."]
    for t in fals:
        if isinstance(t, dict):
            lines.append(
                f"- `{t.get('test_name', 'test')}`: status=`{t.get('status', 'unknown')}` "
                f"evidence_id=`{t.get('evidence_id', '')}`"
            )
    for c in comms:
        if isinstance(c, dict):
            raw_spec = c.get("commitment")
            spec: dict[str, Any] = raw_spec if isinstance(raw_spec, dict) else {}
            lines.append(
                f"- commitment `{spec.get('test_name', 'test')}` "
                f"({spec.get('field', '')} {spec.get('op', '')} {spec.get('value', '')}) "
                f"-> status=`{c.get('status', 'NOT_EVALUABLE')}`"
            )
    return lines


def render_signal_record_markdown(record: dict[str, Any]) -> str:
    """Render a signal record dictionary as clean human-readable Markdown."""
    status_line = str(record.get("review_status") or DRAFT_BANNER)
    raw_stats = record.get("statistics")
    stats: dict[str, Any] = raw_stats if isinstance(raw_stats, dict) else {}
    raw_counts = stats.get("counts")
    counts: dict[str, Any] = raw_counts if isinstance(raw_counts, dict) else {}
    raw_ai = record.get("ai_recommendation")
    ai_rec: dict[str, Any] = raw_ai if isinstance(raw_ai, dict) else {}
    raw_tests = record.get("tests_run")
    tests_run: dict[str, Any] = raw_tests if isinstance(raw_tests, dict) else {}
    lines: list[str] = [
        f"# Signal Record: {record.get('drug', '')} — {record.get('event', '')}",
        "",
        f"> **Status:** {status_line}",
        "",
        "## Identification",
        f"- **Signal ID:** `{record.get('signal_id', '')}`",
        f"- **Run ID:** `{record.get('run_id', '')}`",
        f"- **Drug:** {record.get('drug', '')}",
        f"- **Event:** {record.get('event', '')}",
        f"- **Detection date:** `{record.get('detection_date', '')}`",
        f"- **As-of date:** `{record.get('as_of', '')}`",
        f"- **Source:** {', '.join(str(s) for s in (record.get('source') or [])) or '—'}",
        f"- **Priority:** `{record.get('priority')}`",
        "",
        "## Statistics",
        f"- **Counts:** a={counts.get('a', '—')}, b={counts.get('b', '—')}, "
        f"c={counts.get('c', '—')}, d={counts.get('d', '—')}",
        f"- **PRR:** {stats.get('prr', '—')} "
        f"(CI: {stats.get('prr_ci_lower', '—')} – {stats.get('prr_ci_upper', '—')})",
        f"- **IC / IC025:** {stats.get('ic', '—')} / {stats.get('ic025', '—')}",
        "",
        "## Evidence Citations",
    ]
    ev_list = record.get("evidence") or []
    if not ev_list:
        lines.append("- None recorded.")
    else:
        for ev in ev_list:
            if isinstance(ev, dict):
                lines.append(
                    f"- `{ev.get('evidence_id', '')}` ({ev.get('source', '')}, "
                    f"source_date=`{ev.get('source_date')}`): {ev.get('excerpt', '')}"
                )
    lines.extend(["", "## Tests Run"])
    lines.extend(_fmt_tests_md(tests_run))
    lines.extend(
        [
            "",
            "## AI Recommendation",
            f"- **Decision (enforced):** `{ai_rec.get('verdict_enforced', '')}` "
            f"(raw: `{ai_rec.get('verdict_raw', '')}`, "
            f"override_attempt: `{ai_rec.get('override_attempt', False)}`)",
            f"- **Confidence:** `{ai_rec.get('confidence', '')}`",
            "",
            "## Human Review",
            f"- **Human decision:** {record.get('human_decision') or DRAFT_BANNER}",
            f"- **Reviewer:** {record.get('reviewer') or '—'}",
            f"- **Rationale:** {record.get('rationale') or '—'}",
            f"- **Closure reason:** {record.get('closure_reason') or '—'}",
            "",
            "## Provenance",
            f"- **Config SHA-256:** `{record.get('config_sha256', '')}`",
            f"- **Merkle root:** `{record.get('merkle_root', '')}`",
            "",
            f"_{record.get('disclaimer', '')}_",
            "",
        ]
    )
    return "\n".join(lines)


__all__ = ["DRAFT_BANNER", "build_signal_record", "render_signal_record_markdown"]
