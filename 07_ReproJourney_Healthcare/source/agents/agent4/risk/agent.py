"""Agent 4 -- standard entry point of the Risk Assessment Agent (Guide §3).

    run(agent_input: dict, state: dict) -> dict        # Standard rule 7, synchronous form

This file **only orchestrates**, in four steps; each step lives in a neighbouring file and can be tested on its own:

    validate_input(agent_input, state)                     # structural violation -> error
    adapted = adapt_state(state)                           # DB rows -> engine shape
    evidence = RuleEngine(load_rules()).evaluate(adapted.state)  # ① deterministic
    decision = aggregate(evidence)                         # ② deterministic, frozen dataclass
    narrative = explain_safely(decision, evidence, llm=llm)  # ③ text only
    return build_output(decision, evidence, narrative, state=state, rules=rules)

Responsibility boundary (Guide §3.1):

* **Does**: read state → match rules → produce evidence → aggregate the level → generate the explanation →
  return the standard output and the ``risk_status`` state_update.
* **Does not**: diagnose; talk to the user (no UI); check consent (that is Agent 5's job);
  notify anyone; persist audit (only emits ``audit_events``; writing them to disk is Agent 5's job);
  call Agent 5 internals (the two Agents interact only through state and the orchestrator).

Minimal runnable example (no network, no API key)::

    from agents.agent4.risk.agent import run

    state = {
        "user_id": "u-1",
        "pregnancy": {"gestational_week": 30},
        "symptoms": [],
        "reports": [{"report_id": "rep_001",
                     "extracted_data": {"systolic_bp": 168, "diastolic_bp": 112}}],
        "medical_history": [],
    }
    output = run({"request_id": "req_001", "user_id": "u-1", "task": "assess_risk",
                  "user_message": None, "state": state, "context": {},
                  "requested_by": "orchestrator"}, state)

    output["status"]        # "escalate"
    output["risk_level"]    # "HIGH"
    output["state_update"]  # {"risk_status": {...}}
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from schemas.agent4_agent5.output_contract import validate_agent_input
from schemas.agent4_agent5.state_adapter import adapt_state

from .aggregate import aggregate, error_decision, level_change_direction
from .engine import RuleEngine, highest_level, load_rules, validate_state_shape
from .explain import LLMCallable, explain_safely
from .models import (
    KIND_HIT,
    Evidence,
    Narrative,
    RiskDecision,
    RiskEngineError,
    RuleLoadError,
    RuleTable,
    StateContractError,
)

AGENT_NAME = "risk"

#: Tasks this Agent recognizes. Any other task is an error (allow-list, no guessing).
#: ``run_risk_assessment`` is the name used by the old orchestrator; kept as an alias for a smooth transition.
SUPPORTED_TASKS = ("assess_risk", "run_risk_assessment", "risk_assessment")

_LOGGER = logging.getLogger(__name__)


class InputContractError(RiskEngineError):
    """agent_input itself violates the standard (missing field, user_id mismatch, unknown task)."""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- validation
def validate_input(agent_input: Any, state: Any) -> Dict[str, Any]:
    """Structure validation of the standard Agent Input. Raises if non-compliant; :func:`run` turns it into an error."""

    problems = validate_agent_input(agent_input, state)
    if problems:
        raise InputContractError("; ".join(problems))
    task = agent_input.get("task")
    if task not in SUPPORTED_TASKS:
        raise InputContractError(f"unsupported_task: {task!r}")
    return state if state is not None else agent_input["state"]


# --------------------------------------------------------------------------- audit events
def _audit_event(
    request_id: str,
    action: str,
    *,
    decision_text: str,
    risk_level: str,
    human_required: bool,
    data_accessed: Sequence[str] = (),
    source: Sequence[str] = (),
    tool_used: Optional[str] = None,
) -> Dict[str, Any]:
    """Assemble one audit event per Standard rule 6.

    ``data_accessed`` holds **field paths** only and ``decision`` holds only the level and rule_ids:
    no concrete reading or original user text may appear in the audit log (T4-25).
    """

    return {
        "timestamp": _now(),
        "request_id": request_id,
        "agent": AGENT_NAME,
        "action": action,
        "data_accessed": list(data_accessed),
        "tool_used": tool_used,
        "source": list(source),
        "decision": decision_text,
        "risk_level": risk_level,
        "human_required": human_required,
    }


# --------------------------------------------------------------------------- output enrichment
#: Maps evidence ``entity_type`` to ``risk_status.trigger_type`` (the data
#: dictionary enum is: symptom / report / medical_history / combination /
#: scheduled_check / user_request / unknown).
_TRIGGER_TYPE_BY_ENTITY = {
    "symptom": "symptom",
    "report": "report",
    "medical_history": "medical_history",
    "pregnancy": "scheduled_check",
    "follow_up": "scheduled_check",
}


def _trigger_type(hits: Sequence[Evidence]) -> str:
    """What kind of input triggered this run (``combination`` when mixed)."""

    kinds = list(
        dict.fromkeys(
            _TRIGGER_TYPE_BY_ENTITY[item.entity_type]
            for item in hits
            if item.entity_type in _TRIGGER_TYPE_BY_ENTITY
        )
    )
    if not kinds:
        return "unknown"
    return kinds[0] if len(kinds) == 1 else "combination"


def _entity_ids(hits: Sequence[Evidence], entity_type: str) -> List[str]:
    """Ids of the entities behind the hits (empty list when none were supplied)."""

    return list(
        dict.fromkeys(
            entity_id
            for item in hits
            if item.entity_type == entity_type
            for entity_id in item.entity_ids
        )
    )


def _primary_rule_id(hits: Sequence[Evidence]) -> Optional[str]:
    """``rule_id`` of the strongest hit: HIGH beats MODERATE beats anything else."""

    if not hits:
        return None
    top = highest_level(hits)
    for item in hits:
        if item.level == top:
            return item.rule_id
    return hits[0].rule_id


def _previous_level(state: Optional[Dict[str, Any]]) -> Optional[str]:
    """``risk_status.level`` of the record that is already stored, if any."""

    if not isinstance(state, dict):
        return None
    previous = state.get("risk_status")
    if isinstance(previous, dict) and isinstance(previous.get("level"), str):
        return previous["level"]
    return None


def _risk_status_payload(
    decision: RiskDecision,
    hits: Sequence[Evidence],
    state: Optional[Dict[str, Any]],
    rules: Optional[RuleTable],
) -> Dict[str, Any]:
    """Build the ``risk_status`` record: the columns Agent 4 is responsible for.

    Field names and enum values follow the data dictionary. Two deliberate
    choices:

    * Agent 4 never claims that an escalation already happened -- ``escalated``
      belongs to Agent 5 / the orchestrator, so a HIGH assessment reports
      ``escalation_status="pending"``.
    * ``level_change_direction`` is computed against the *stored* level, which is
      how two HIGH assessments in a row become ``"unchanged"`` instead of two
      identical alerts (alert fatigue).
    """

    defaults = (rules.section("output") if rules is not None else {}) or {}
    requires_human = decision.requires_human
    primary_rule = _primary_rule_id(hits)

    category_overrides = defaults.get("risk_category_by_rule") or {}
    risk_category = str(
        category_overrides.get(primary_rule) or defaults.get("risk_category") or "other"
    )
    urgency = str((defaults.get("urgency_by_level") or {}).get(decision.risk_level) or "routine")
    escalation_status = str(
        defaults.get(
            "escalation_status_when_required"
            if requires_human
            else "escalation_status_when_not_required"
        )
        or ("pending" if requires_human else "not_required")
    )
    human_review_status = str(
        defaults.get(
            "human_review_status_when_required"
            if requires_human
            else "human_review_status_when_not_required"
        )
        or ("pending" if requires_human else "not_required")
    )
    previous_level = _previous_level(state)

    return {
        "level": decision.risk_level,
        "reasons": list(decision.reasons),
        "requires_human": requires_human,
        "trigger_type": _trigger_type(hits),
        "related_symptom_ids": _entity_ids(hits, "symptom"),
        "related_report_ids": _entity_ids(hits, "report"),
        "rule_id": primary_rule,
        "rule_version": f"v{rules.version}" if rules is not None else None,
        "risk_category": risk_category,
        "urgency": urgency,
        "escalation_status": escalation_status,
        "human_review_required": requires_human,
        "human_review_status": human_review_status,
        "previous_level": previous_level,
        "level_change_direction": level_change_direction(previous_level, decision.risk_level),
        "is_current": True,
        "assessed_by": str(defaults.get("assessed_by") or "agent_4"),
        "agent_version": str(defaults.get("agent_version") or "v1.0"),
        "rule_engine_version": rules.source_ref if rules is not None else None,
        "data_source": str(defaults.get("data_source") or "system"),
        "schema_version": str(defaults.get("schema_version") or "v1.0"),
        "assessed_at": _now(),
    }


# --------------------------------------------------------------------------- assembling the output
def build_output(
    request_id: str,
    decision: RiskDecision,
    evidence: Sequence[Evidence],
    narrative: Narrative,
    *,
    data_accessed: Sequence[str] = (),
    source: Sequence[str] = (),
    state: Optional[Dict[str, Any]] = None,
    rules: Optional[RuleTable] = None,
) -> Dict[str, Any]:
    """Standard Agent Output (10 fields).

    Structural isolation lands right here: ``status`` / ``risk_level`` /
    ``requires_human`` are read from ``decision`` only, while ``narrative``
    contributes nothing but ``summary`` and ``next_action``. Even if ``narrative``
    is swapped for an arbitrary object, the level cannot change (T4-19).

    ``state`` and ``rules`` are optional keyword arguments so that
    ``build_output()`` stays a pure function for tests. When they are supplied,
    ``state_update.risk_status`` is filled with the data dictionary columns Agent
    4 owns (trigger_type, rule_id, related_*_ids, previous_level,
    level_change_direction, ...).
    """

    hits = [item for item in evidence if item.kind == KIND_HIT]
    rule_ids = list(dict.fromkeys(item.rule_id for item in hits))
    state_update: Dict[str, Any] = {}
    if decision.status != "error":
        state_update = {"risk_status": _risk_status_payload(decision, hits, state, rules)}

    events = [
        _audit_event(
            request_id,
            "assess_risk",
            decision_text=(
                f"{decision.risk_level}; rules={','.join(rule_ids) or 'none'}; {decision.status}"
            ),
            risk_level=decision.risk_level,
            human_required=decision.requires_human,
            data_accessed=data_accessed,
            source=source,
            tool_used="rule_engine",
        ),
        _audit_event(
            request_id,
            "explain_risk",
            decision_text=(
                f"narrative_source={narrative.source}"
                + (f"; fallback={narrative.fallback_reason}" if narrative.fallback_reason else "")
            ),
            risk_level=decision.risk_level,
            human_required=False,
            data_accessed=["risk_status.level"],
            source=source,
            tool_used=narrative.source,
        ),
    ]

    return {
        "agent": AGENT_NAME,
        "status": decision.status,
        "summary": narrative.summary,
        "evidence": [item.to_dict() for item in evidence],
        "next_action": list(narrative.next_action),
        "risk_level": decision.risk_level,
        "requires_human": decision.requires_human,
        "state_update": state_update,
        "audit_events": events,
        "error": decision.error,
    }


def build_error_output(
    agent_input: Any, exc: Exception, *, rules: Optional[RuleTable] = None
) -> Dict[str, Any]:
    """Any exception -> ``status="error"`` / ``risk_level="UNKNOWN"``. Never LOW."""

    request_id = ""
    if isinstance(agent_input, dict) and isinstance(agent_input.get("request_id"), str):
        request_id = agent_input["request_id"]
    error_kind = _error_kind(exc)
    # Record only the error category; never print the state content (Standard §5.4).
    _LOGGER.warning("agent4_error kind=%s", error_kind)
    decision = error_decision(error_kind)
    templates = (rules.section("templates") if rules else {}) or {}
    summary = str(
        (templates.get("summary") or {}).get("UNKNOWN")
        or "This assessment could not be completed. Please retry later or contact a human for help."
    )
    return {
        "agent": AGENT_NAME,
        "status": "error",
        "summary": summary,
        "evidence": [],
        "next_action": ["Please retry later; if it keeps failing, contact a human for help"],
        "risk_level": "UNKNOWN",
        "requires_human": False,
        "state_update": {},
        "audit_events": [
            _audit_event(
                request_id,
                "assess_risk_error",
                decision_text=f"error; kind={error_kind}",
                risk_level="UNKNOWN",
                human_required=False,
                data_accessed=[],
                source=[],
                tool_used=None,
            )
        ],
        "error": error_kind,
    }


def _error_kind(exc: Exception) -> str:
    """Error category (enumerable and countable); contains no user data that an exception message might carry."""

    if isinstance(exc, RuleLoadError):
        return str(exc).split(":")[0] or "rule_table_error"
    if isinstance(exc, StateContractError):
        return "state_contract_violation"
    if isinstance(exc, InputContractError):
        return "input_contract_violation"
    return f"internal_error:{type(exc).__name__}"


# --------------------------------------------------------------------------- entry point
def run(
    agent_input: Dict[str, Any],
    state: Optional[Dict[str, Any]] = None,
    *,
    llm: Optional[LLMCallable] = None,
    rules_path: Optional[str] = None,
) -> Dict[str, Any]:
    """The single entry point of Standard rule 7. **Does not modify the given state**; changes are returned only via state_update.

    ``llm`` is an optional explanation-layer adapter (dependency injection). Omitted = template text,
    which is the default and the path used by tests and the demo.
    """

    rules: Optional[RuleTable] = None
    try:
        resolved_state = validate_input(agent_input, state)
        rules = load_rules(rules_path)
        # Shape validation runs on the RAW state, so a malformed field is still
        # reported as error before the adapter gets a chance to reinterpret it
        # (T4-06: symptoms as a mapping must stay an error).
        validate_state_shape(resolved_state)
        adapted = adapt_state(resolved_state)  # database rows -> engine shape
        engine = RuleEngine(rules)
        evidence = engine.evaluate(adapted.state)  # ① deterministic
        decision = aggregate(evidence)  # ② deterministic
        narrative = explain_safely(decision, evidence, rules, llm=llm)  # ③ text only
        # Audit trail: paths the engine read plus the raw database columns the
        # adapter consumed (e.g. pregnancy.gestational_day). Paths only.
        data_accessed = list(
            dict.fromkeys(engine.data_accessed(adapted.state) + list(adapted.data_accessed))
        )
        return build_output(
            agent_input["request_id"],
            decision,
            evidence,
            narrative,
            data_accessed=data_accessed,
            source=[rules.source_ref],
            state=resolved_state,
            rules=rules,
        )
    except Exception as exc:  # fail closed, run() never raises
        return build_error_output(agent_input, exc, rules=rules)


__all__ = [
    "AGENT_NAME",
    "SUPPORTED_TASKS",
    "InputContractError",
    "build_error_output",
    "build_output",
    "run",
    "validate_input",
]
