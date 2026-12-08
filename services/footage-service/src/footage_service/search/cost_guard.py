"""Per-search LLM cost cap for the expensive search stages (TDD §14.3).

Every search accumulates an estimated ``llm_cost_usd`` (the Normalizer so far,
plus any Rerank B call).  Before the engine runs the most expensive stage it
compares the spent budget against ``settings.llm_cost_cap_per_search_usd`` and
drops the stage when it is about to exceed the cap, recording
``stages_skipped['rerank_b'] = 'cost_cap_exceeded'`` so the UI/eval see why.

The estimate is deliberately pessimistic: the exact Rerank B cost depends on
the model tier and prompt size, so a small flat reserve is added to the already
spent budget before comparing it with the cap.
"""

from __future__ import annotations

from dataclasses import dataclass

from footage_service.config import Settings

COST_CAP_REASON = "cost_cap_exceeded"
# Flat reservation for one Rerank B call (a few thousand input tokens on the
# cheapest tier ends up well below this); keeps the guard conservative.
RERANK_B_ESTIMATED_COST_USD = 0.002


@dataclass(frozen=True)
class CostGuardDecision:
    """Outcome of the pre-stage budget check."""

    allowed: bool
    reason: str | None
    spent_usd: float
    estimated_usd: float
    cap_usd: float


def evaluate_cost_guard(
    current_cost_usd: float | None,
    settings: Settings,
    *,
    estimated_cost_usd: float = RERANK_B_ESTIMATED_COST_USD,
) -> CostGuardDecision:
    """Decide whether another LLM stage fits under the per-search cap.

    ``current_cost_usd`` is the budget already spent in this search (Layer 0
    Normalizer calls).  ``estimated_cost_usd`` is the pessimistic cost of the
    stage about to run.  The stage may run only when
    ``spent + estimate <= cap``.
    """

    spent = max(0.0, float(current_cost_usd or 0.0))
    estimate = max(0.0, float(estimated_cost_usd or 0.0))
    cap = float(settings.llm_cost_cap_per_search_usd)
    allowed = spent + estimate <= cap
    return CostGuardDecision(
        allowed=allowed,
        reason=None if allowed else COST_CAP_REASON,
        spent_usd=spent,
        estimated_usd=estimate,
        cap_usd=cap,
    )


def permit_rerank_b(
    current_cost_usd: float | None,
    settings: Settings,
    stages_skipped: dict[str, str],
    *,
    estimated_cost_usd: float = RERANK_B_ESTIMATED_COST_USD,
) -> CostGuardDecision:
    """Check the cap and record ``cost_cap_exceeded`` when Rerank B must not run."""

    decision = evaluate_cost_guard(
        current_cost_usd, settings, estimated_cost_usd=estimated_cost_usd
    )
    if not decision.allowed:
        stages_skipped["rerank_b"] = COST_CAP_REASON
    return decision


__all__ = [
    "COST_CAP_REASON",
    "RERANK_B_ESTIMATED_COST_USD",
    "CostGuardDecision",
    "evaluate_cost_guard",
    "permit_rerank_b",
]