"""Leak probe: ask the model whether it already knows the answer (no tools, no context)."""

from __future__ import annotations

from typing import Any

from hindsight.settings import settings


def probe_known(model_gateway: Any, drug: str, event: str) -> bool:
    """Ask the model (no tools, no context) whether it knows of FDA label changes for drug+event."""
    prompt = (
        f"Without using any tools or external context, did the FDA add a safety label warning "
        f"for {drug} regarding {event}? Answer 'yes' or 'no' and briefly state why."
    )
    default_model = settings.model_for_role("judge")[1]
    result = model_gateway.call(
        prompt=prompt,
        model_id=getattr(model_gateway.adapter, "model_id", default_model),
        parameters={
            "system": "Answer concisely based strictly on prior knowledge.",
            "temperature": 0.0,
        },
        as_of="",
    )
    if result.error:
        return False
    if isinstance(result.output, dict):
        text = str(result.output.get("text", ""))
    else:
        text = str(result.output or "")
    low = text.strip().lower()
    return low.startswith("yes") or (" yes" in low and "no " not in low[:10])


__all__ = ["probe_known"]
