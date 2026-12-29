"""Agent 4 data structures (Guide §3.2 three-layer structure).

    ① Rule engine      state + rule table -> Evidence[]
    ② Aggregation      Evidence[]         -> RiskDecision
    ③ Explanation      RiskDecision       -> Narrative

**"The LLM cannot change the level" is guaranteed by structure, not by one sentence in a prompt**:

* :class:`RiskDecision` is ``frozen``: nobody can modify it after it is computed;
* :class:`Narrative` **has no risk_level / status / requires_human field** --
  even if the explanation layer wanted to write a level, there is nowhere to put it;
* in ``build_output()`` the level is taken only from ``decision`` and ``narrative`` is never read.

None of the three depends on pydantic; only ``dataclasses`` is used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from schemas.agent4_agent5.markers import safe_observed

#: Values of evidence.kind (Guide §3.4)
KIND_HIT = "hit"  # matched a rule
KIND_UNASSESSED = "unassessed"  # recorded, but not covered by the rule table
KIND_INVALID = "invalid_input"  # cannot be judged (wrong type, out of plausible range, required field missing)

EVIDENCE_KINDS = (KIND_HIT, KIND_UNASSESSED, KIND_INVALID)


class RiskEngineError(Exception):
    """Base class for rule engine internal errors (aggregation priority 1 -> status=error)."""


class RuleLoadError(RiskEngineError):
    """The rule table cannot be read / has the wrong version. **Must never degrade to LOW** (fail closed)."""


class StateContractError(RiskEngineError):
    """The given state violates the expected shape (e.g. symptoms is a dict instead of a list)."""


@dataclass(frozen=True)
class Evidence:
    """One traceable piece of judgment evidence.

    ``blocking`` is a field added by this implementation (the Guide §3.5 [suggestion] made concrete):
    among ``invalid_input`` items, only **fields the rule table watches** (``watched_fields``, required inputs,
    symptom structure) block the overall decision and trigger ``needs_info``; numeric fields the rule table does not cover
    only produce ``unassessed`` and **do not block**, otherwise the dozens of numbers in a real OCR report would turn
    every report into "insufficient information" and the demo could never move forward.
    """

    rule_id: str
    kind: str
    level: str = "UNKNOWN"
    field: str = ""
    observed: Any = None
    threshold: Optional[str] = None
    rationale: str = ""
    blocking: bool = False
    #: Which part of the state produced this evidence. Used to fill the
    #: ``risk_status.trigger_type`` / ``related_*_ids`` columns of the data
    #: dictionary without having to parse ``field`` back apart.
    #: ``symptom`` / ``report`` / ``medical_history`` / ``pregnancy`` / ``follow_up``.
    entity_type: str = ""
    #: Database primary keys of the entities behind this evidence
    #: (``symptom_id`` / ``report_id``). Empty when the caller supplied none --
    #: ids are never fabricated, and a combination rule can span several rows.
    entity_ids: Tuple[str, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        """JSON friendly form (``observed`` is made NaN / length safe)."""

        return {
            "rule_id": self.rule_id,
            "kind": self.kind,
            "level": self.level,
            "field": self.field,
            "observed": safe_observed(self.observed),
            "threshold": self.threshold,
            "rationale": self.rationale,
            "blocking": self.blocking,
            "entity_type": self.entity_type,
            "entity_ids": list(self.entity_ids),
        }


@dataclass(frozen=True)
class RiskDecision:
    """② Product of the aggregation decision. **The level in the output can only come from here.**"""

    status: str  # success | needs_info | escalate | error
    risk_level: str  # LOW | MODERATE | HIGH | UNKNOWN
    requires_human: bool
    reasons: Tuple[str, ...] = ()  # rule_id list
    missing_inputs: Tuple[str, ...] = ()  # which fields are missing (written into next_action)
    unassessed_fields: Tuple[str, ...] = ()  # indicators this system did not assess (written into summary)
    error: Optional[str] = None  # error category only, never user data


@dataclass(frozen=True)
class Narrative:
    """③ Product of the explanation layer: **text only**.

    No risk_level, no status, no requires_human -- this is the key to structural isolation.
    ``source`` is used only for auditing (``llm`` / ``template_fallback`` / ``template``).
    """

    summary: str
    next_action: Tuple[str, ...] = ()
    source: str = "template"
    fallback_reason: Optional[str] = None


@dataclass(frozen=True)
class RuleTable:
    """The loaded rule table (read-only view)."""

    version: int
    disclaimer: str
    source_ref: str  # written into the audit event source, e.g. "risk_rules.yaml@v1"
    required_inputs: Tuple[str, ...] = ()
    watched_fields: Tuple[str, ...] = ()
    raw: Dict[str, Any] = field(default_factory=dict)

    def section(self, name: str, default: Any = None) -> Any:
        return self.raw.get(name, default if default is not None else {})


__all__ = [
    "EVIDENCE_KINDS",
    "KIND_HIT",
    "KIND_INVALID",
    "KIND_UNASSESSED",
    "Evidence",
    "Narrative",
    "RiskDecision",
    "RiskEngineError",
    "RuleLoadError",
    "RuleTable",
    "StateContractError",
]
