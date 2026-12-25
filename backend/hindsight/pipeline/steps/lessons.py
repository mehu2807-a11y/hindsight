"""Pipeline step: time-locked experiential memory retrieval (source_date <= T)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from hindsight.pipeline.context import StepContext
from hindsight.pipeline.registry import step


class LessonsStepInput(BaseModel):
    as_of: str = ""
    query: str = ""
    drug_class: str = ""
    top_k: int = 3


class LessonsStepOutput(BaseModel):
    lessons: list[str] = Field(default_factory=list)


@step(name="lessons", version="1")
def run_lessons(ctx: StepContext, inp: LessonsStepInput) -> LessonsStepOutput:
    """Retrieve up to top_k lessons strictly dated source_date <= as_of."""
    if ctx.lesson_store is None:
        return LessonsStepOutput()
    items = ctx.lesson_store.retrieve(
        as_of=inp.as_of or ctx.as_of,
        query=inp.query,
        drug_class=inp.drug_class,
        top_k=inp.top_k,
    )
    return LessonsStepOutput(lessons=[ls.text for ls in items])


__all__ = ["LessonsStepInput", "LessonsStepOutput", "run_lessons"]
