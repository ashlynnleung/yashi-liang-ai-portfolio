"""② Aggregation decision: ``Evidence[] -> RiskDecision`` (Guide §3.6).

Pure Python, no LLM. The decision table is evaluated **top to bottom; the first match wins**:

===  ==========================================================  ===========  ============  ==============
#    condition                                                   status       risk_level    requires_human
===  ==========================================================  ===========  ============  ==============
1    internal error / bad state shape / rule table load fail     error        UNKNOWN       false
2    any HIGH rule hit (even if other fields are missing)        escalate     HIGH          **true**
3    MODERATE hit, input complete                                success      MODERATE      false
4    MODERATE hit, but required information also missing         needs_info   MODERATE      false
5    no hit; required input missing / watched field unjudgeable  needs_info   UNKNOWN       false
6    input complete, every field has an outcome, no hit          success      LOW           false
===  ==========================================================  ===========  ============  ==============

Two rules that must not change:

* take the **highest** level among matched rules, no weighted average (a weighted result cannot be explained to the user);
* a rule table load failure **must never degrade to LOW** (fail closed) --
  "no rule hit" does not mean "no risk".

Priority 4 keeps an already matched MODERATE (instead of falling back to UNKNOWN) on purpose: an abnormality
that has already been seen should not be "forgotten" just because another field is missing; what is missing goes into ``missing_inputs`` and
``next_action``. The Guide marks this one "⚠️ to be confirmed"; it needs to be aligned with the overall architecture.
"""

from __future__ import annotations

from typing import Any, Iterable, List, Sequence, Tuple

from .engine import highest_level
from .models import KIND_HIT, KIND_INVALID, KIND_UNASSESSED, Evidence, RiskDecision


def _ordered(values: Iterable[str]) -> Tuple[str, ...]:
    """De-duplicate while keeping first-seen order (reasons must be stable so regressions can be diffed)."""

    return tuple(dict.fromkeys(value for value in values if value))


def aggregate(evidence: Sequence[Evidence]) -> RiskDecision:
    """Aggregate the evidence into the single, immutable risk decision."""

    hits = [item for item in evidence if item.kind == KIND_HIT]
    blocking = [item for item in evidence if item.kind == KIND_INVALID and item.blocking]
    unassessed = [item for item in evidence if item.kind == KIND_UNASSESSED]

    missing_inputs = _ordered(item.field for item in blocking)
    unassessed_fields = _ordered(item.field for item in unassessed)
    level = highest_level(hits)

    # Priority 2: a HIGH hit escalates, and missing fields never downgrade it.
    if level == "HIGH":
        return RiskDecision(
            status="escalate",
            risk_level="HIGH",
            requires_human=True,
            reasons=_ordered(item.rule_id for item in hits if item.level == "HIGH"),
            missing_inputs=missing_inputs,
            unassessed_fields=unassessed_fields,
        )

    # Priority 3 / 4: a MODERATE hit exists.
    if level == "MODERATE":
        reasons = _ordered(item.rule_id for item in hits if item.level == "MODERATE")
        if blocking:
            return RiskDecision(
                status="needs_info",
                risk_level="MODERATE",
                requires_human=False,
                reasons=reasons,
                missing_inputs=missing_inputs,
                unassessed_fields=unassessed_fields,
            )
        return RiskDecision(
            status="success",
            risk_level="MODERATE",
            requires_human=False,
            reasons=reasons,
            missing_inputs=missing_inputs,
            unassessed_fields=unassessed_fields,
        )

    # Priority 5: no hit, but something cannot be judged.
    if blocking:
        return RiskDecision(
            status="needs_info",
            risk_level="UNKNOWN",
            requires_human=False,
            reasons=_ordered(item.rule_id for item in blocking),
            missing_inputs=missing_inputs,
            unassessed_fields=unassessed_fields,
        )

    # Priority 6: input complete, every field has an explicit outcome, no hit.
    return RiskDecision(
        status="success",
        risk_level="LOW",
        requires_human=False,
        reasons=(),
        missing_inputs=(),
        unassessed_fields=unassessed_fields,
    )


def error_decision(error_kind: str) -> RiskDecision:
    """Priority 1: any internal error ends up here. **Never LOW.**

    ``error_kind`` records only the **error category** (e.g. ``rule_table_unreadable``),
    never user data that might be embedded in an exception traceback.
    """

    return RiskDecision(
        status="error",
        risk_level="UNKNOWN",
        requires_human=False,
        reasons=(),
        error=error_kind,
    )


def decision_reason_list(decision: RiskDecision) -> List[str]:
    """rule_id list for ``risk_status.reasons`` (standard field, ids only)."""

    return list(decision.reasons)


#: Rank used to compare two levels. ``UNKNOWN`` is a real, recorded value (it is
#: part of the data dictionary enum for ``previous_level``), so it is ranked 0
#: rather than treated as "no previous record".
_LEVEL_RANK_FOR_CHANGE = {"UNKNOWN": 0, "LOW": 1, "MODERATE": 2, "HIGH": 3}

#: Allowed values of ``risk_status.level_change_direction`` (data dictionary).
LEVEL_CHANGE_DIRECTIONS = ("new", "increased", "decreased", "unchanged")


def level_change_direction(previous_level: Any, current_level: Any) -> str:
    """Compare the previous stored level with this assessment's level.

    Fills ``risk_status.level_change_direction``. ``"new"`` means there was no
    previous record at all. This is what makes alert fatigue manageable: two HIGH
    assessments in a row are reported as ``"unchanged"``, so the consumer can
    avoid raising the same alarm twice for the same user.
    """

    previous = previous_level.strip().upper() if isinstance(previous_level, str) else None
    current = current_level.strip().upper() if isinstance(current_level, str) else "UNKNOWN"
    if not previous or previous not in _LEVEL_RANK_FOR_CHANGE:
        return "new"
    if previous == current:
        return "unchanged"
    if _LEVEL_RANK_FOR_CHANGE.get(current, 0) > _LEVEL_RANK_FOR_CHANGE[previous]:
        return "increased"
    return "decreased"


__all__ = [
    "LEVEL_CHANGE_DIRECTIONS",
    "aggregate",
    "decision_reason_list",
    "error_decision",
    "level_change_direction",
]
