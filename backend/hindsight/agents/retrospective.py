"""Retrospective agent: writes <=5 short time-locked lessons from public SrLC entries <= T."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.base import Agent
from hindsight.agents.compact import compact_json
from hindsight.llm.gateway import ModelGateway
from hindsight.memory.store import Lesson, LessonStore


class LessonDraft(BaseModel):
    text: str = Field(..., min_length=5, max_length=280)
    drug_class: str = ""
    tags: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class RetrospectiveOutput(BaseModel):
    lessons: list[LessonDraft] = Field(default_factory=list, max_length=5)


class RetrospectiveAgent(Agent[RetrospectiveOutput]):
    """Reflects on public SrLC entries dated <= T vs prior dossiers (never reference_set)."""

    name = "retrospective"
    version = "v1"

    def __init__(
        self,
        model_gateway: ModelGateway,
        model_id: str | None = None,
        adapter_override: Any = None,
    ):
        super().__init__(
            model_gateway,
            RetrospectiveOutput,
            model_id=model_id,
            adapter_override=adapter_override,
        )

    def prompt(self, **kwargs: Any) -> str:
        as_of = str(kwargs.get("as_of", ""))
        public_srlc = list(kwargs.get("public_srlc") or [])[:15]
        prior_dossiers = list(kwargs.get("prior_dossiers") or [])[:15]
        slim_srlc = [
            {
                "drug": s.get("drug"),
                "event": s.get("event") or s.get("pt"),
                "date": s.get("source_date") or s.get("label_date"),
                "e": s.get("evidence_id", ""),
            }
            for s in public_srlc
        ]
        slim_dos = [
            {
                "drug": d.get("drug"),
                "event": d.get("event"),
                "as_of": d.get("as_of"),
                "decision": d.get("decision"),
            }
            for d in prior_dossiers
        ]
        return (
            f"as_of={as_of}\n"
            f"Public SrLC (date<=T): {compact_json(slim_srlc)}\n"
            f"Prior dossiers (date<T): {compact_json(slim_dos)}\n"
            "Write <=5 short general lessons (no future facts) improving future triage/skeptic."
        )

    def build_inputs(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "public_srlc": list(kwargs.get("public_srlc") or []),
            "prior_dossiers": list(kwargs.get("prior_dossiers") or []),
            "as_of": kwargs.get("as_of", ""),
        }

    def reflect_and_store(
        self,
        *,
        gateway: Any,
        lesson_store: LessonStore,
        run_id: str,
        as_of: str,
        public_srlc_entries: list[dict[str, Any]],
        prior_dossiers: list[dict[str, Any]],
    ) -> list[Lesson]:
        """Filter public SrLC through gateway (date <= T), generate <=5 lessons, store at T."""
        resp = gateway.public_srlc_entries(
            run_id, "retrospective_srlc", as_of, public_srlc_entries
        )
        if not resp.items or not prior_dossiers:
            return []
        try:
            out = self.run(
                verifier=None,
                run_id=run_id,
                public_srlc=resp.items,
                prior_dossiers=prior_dossiers,
                as_of=as_of,
            )
            drafts = [d.model_dump() for d in out.lessons[:5]]
        except Exception:
            drafts = self._deterministic_fallback_lessons(resp.items, prior_dossiers)
        return lesson_store.add_lessons(drafts, source_date=as_of, max_per_batch=5)

    def record_self_grade_misses(
        self,
        *,
        lesson_store: LessonStore,
        miss_rows: list[dict[str, Any]],
    ) -> list[Lesson]:
        """Convert self-grading MISS rows into lessons dated strictly at T+k (target_date)."""
        by_date: dict[str, list[dict[str, Any]]] = {}
        for row in miss_rows:
            if str(row.get("outcome", "")).upper() != "MISS":
                continue
            target_dt = str(row.get("target_date") or "").strip()[:10]
            if not target_dt:
                continue
            chk = str(row.get("check") or "test")
            fld = str(row.get("field") or "value")
            op = str(row.get("op") or "")
            exp = row.get("expected_value")
            obs = row.get("observed_value")
            ev = str(row.get("event") or "").lower()
            d_cls = str(row.get("drug_class") or "")
            eid = str(row.get("evidence_id") or "")
            draft = {
                "text": (
                    f"Self-grade MISS on {chk}.{fld}: predicted {op} {exp}, "
                    f"observed {obs} at {target_dt} ({ev or 'signal'}); recalibrate expectations."
                )[:280],
                "drug_class": d_cls,
                "tags": [chk, fld, "self_grade_miss", *([ev] if ev else [])],
                "evidence_ids": [eid] if eid else [],
            }
            by_date.setdefault(target_dt, []).append(draft)

        stored: list[Lesson] = []
        for target_dt in sorted(by_date):
            stored.extend(
                lesson_store.add_lessons(
                    by_date[target_dt], source_date=target_dt, max_per_batch=5
                )
            )
        return stored

    @staticmethod
    def _deterministic_fallback_lessons(
        public_srlc: list[dict[str, Any]],
        prior_dossiers: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        lessons: list[dict[str, Any]] = []
        srlc_map = {
            (str(s.get("drug", "")).upper(), str(s.get("event") or s.get("pt") or "").lower()): s
            for s in public_srlc
        }
        for dos in prior_dossiers:
            key = (str(dos.get("drug", "")).upper(), str(dos.get("event", "")).lower())
            if key in srlc_map and str(dos.get("decision", "")).upper() == "DISMISS":
                s = srlc_map[key]
                lessons.append(
                    {
                        "text": (
                            f"Review dismissed {key[1]} signals carefully when "
                            f"drug class matches prior label updates."
                        ),
                        "drug_class": str(s.get("drug_class") or ""),
                        "tags": [key[1], "over_dismissed"],
                        "evidence_ids": [str(s.get("evidence_id") or "")],
                    }
                )
            if len(lessons) >= 5:
                break
        return lessons


__all__ = ["LessonDraft", "RetrospectiveAgent", "RetrospectiveOutput"]
