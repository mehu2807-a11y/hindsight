"""Pipeline step: Judge decision with optional dual-model abstention (NEEDS_HUMAN)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from hindsight.agents.judge import JudgeAgent
from hindsight.llm.adapters import FakeAdapter
from hindsight.llm.gateway import ModelMismatchError
from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step
from hindsight.settings import settings


class JudgeStepInput(BaseModel):
    drug: str
    display_drug: str = ""
    event: str
    as_of: str = ""
    stats: dict[str, Any] = Field(default_factory=dict)
    features: dict[str, Any] = Field(default_factory=dict)
    objections: list[dict[str, Any]] = Field(default_factory=list)
    rebuttals: list[dict[str, Any]] = Field(default_factory=list)
    test_results: list[dict[str, Any]] = Field(default_factory=list)
    require_test_evidence: bool = False
    lessons: list[str] = Field(default_factory=list)
    label: dict[str, Any] = Field(default_factory=dict)
    literature: dict[str, Any] = Field(default_factory=dict)
    mechanism: dict[str, Any] = Field(default_factory=dict)
    enable_dual_judge: bool = False
    judge_secondary_model_id: str = ""


class JudgeStepOutput(BaseModel):
    verdict: dict[str, Any] = Field(default_factory=dict)
    model_id: str = ""
    served_model: str = ""
    tokens: int = 0
    cost_usd: float = 0.0
    cache_hit: bool = False


def _fallback_verdict(stats: dict[str, Any], exc: Exception) -> dict[str, Any]:
    ic025_v = float(stats.get("ic025") or 0.0)
    a_v = int((stats.get("counts") or {}).get("a", 0))
    return {
        "decision": "JUDGE_FAILED",
        "confidence": "low",
        "error_type": type(exc).__name__,
        "error": str(exc)[:300],
        "reasons": [
            {
                "reason": f"Judge call failed ({type(exc).__name__}); no statistical fallback used",
                "evidence_ids": [str(stats.get("evidence_id") or "")],
            }
        ],
        "ic025": ic025_v,
        "a": a_v,
        "p_label_change_24m": 0.0,
        "cited_test_evidence_ids": [],
        "checks": [],
    }


def _call_single(
    agent: JudgeAgent, ctx: StepContext, inp: JudgeStepInput
) -> tuple[dict[str, Any], str, str, int, float, bool]:
    try:
        out = agent.run(
            verifier=ctx.verifier,
            run_id=ctx.run_id,
            drug=inp.display_drug or inp.drug.upper(),
            event=inp.event.lower(),
            stats=inp.stats,
            features=inp.features,
            objections=inp.objections,
            rebuttals=inp.rebuttals,
            test_results=inp.test_results,
            require_test_evidence=inp.require_test_evidence,
            lessons=inp.lessons,
            label=inp.label,
            literature=inp.literature,
            mechanism=inp.mechanism,
            as_of=inp.as_of or ctx.as_of,
        )
        out.ic025 = float(inp.stats.get("ic025") or 0.0)
        out.a = int((inp.stats.get("counts") or {}).get("a", 0))
        lc = agent.last_call
        return (
            out.model_dump(),
            lc.model_id if lc else "",
            lc.served_model if lc else "",
            lc.tokens if lc else 0,
            lc.cost_usd if lc else 0.0,
            lc.cache_hit if lc else False,
        )
    except ModelMismatchError:
        raise
    except Exception as exc:
        return (_fallback_verdict(inp.stats, exc), "", "", 0, 0.0, False)


@step(name="judge", version="2")
def run_judge(ctx: StepContext, inp: JudgeStepInput) -> JudgeStepOutput:
    """Emit structured decision, confidence, p_label_change_24m, and optional dual abstention."""
    mg = ctx.ensure_model_gateway()
    mid, adapter = (
        (None, None)
        if isinstance(mg.adapter, FakeAdapter)
        else (settings.model_for_role("judge")[1], ctx.adapters_by_role.get("judge"))
    )
    primary = JudgeAgent(mg, model_id=mid, adapter_override=adapter)
    verdict, p_mid, p_srv, p_tok, p_cost, p_hit = _call_single(primary, ctx, inp)

    if inp.enable_dual_judge:
        sec_adapter = ctx.judge_secondary_adapter or ctx.adapters_by_role.get("judge_secondary")
        sec_mid = inp.judge_secondary_model_id or (
            "gemini-3.5-flash-lite"
            if sec_adapter is not None and not isinstance(sec_adapter, FakeAdapter)
            else None
        )
        secondary = JudgeAgent(mg, model_id=sec_mid, adapter_override=sec_adapter)
        s_verdict, _, s_srv, s_tok, s_cost, _ = _call_single(secondary, ctx, inp)
        p_dec = str(verdict.get("decision") or "MONITOR").upper()
        s_dec = str(s_verdict.get("decision") or "MONITOR").upper()
        disagreed = p_dec != s_dec
        p_prob = float(verdict.get("p_label_change_24m") or 0.0)
        s_prob = float(s_verdict.get("p_label_change_24m") or 0.0)
        verdict["p_label_change_24m"] = round(0.5 * (p_prob + s_prob), 4)
        verdict["dual_judge"] = {
            "primary_decision": p_dec,
            "secondary_decision": s_dec,
            "primary_served_model": p_srv,
            "secondary_served_model": s_srv,
            "disagreement": disagreed,
        }
        if disagreed:
            verdict["decision"] = "NEEDS_HUMAN"
            verdict["confidence"] = "low"
            verdict["abstained"] = True
        else:
            verdict["abstained"] = False
        p_tok += s_tok
        p_cost += s_cost

    return JudgeStepOutput(
        verdict=verdict,
        model_id=p_mid,
        served_model=p_srv,
        tokens=p_tok,
        cost_usd=p_cost,
        cache_hit=p_hit,
    )


__all__ = ["JudgeStepInput", "JudgeStepOutput", "run_judge"]
