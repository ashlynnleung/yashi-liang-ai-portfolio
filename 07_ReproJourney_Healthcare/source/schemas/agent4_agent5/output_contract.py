"""The **executable version** of the team-wide contract (Guide §1.2 / §1.3 / §1.4, Standard rules 4-6).

This file turns the "three JSON sections in the standard" into three functions that can be called directly:

* :func:`assert_valid_output`  -- the 10 fields of the Standard Agent Output
* :func:`validate_audit_event` -- the 10 fields of the Audit Event
* :func:`validate_agent_input` —— Standard Agent Input

Why dicts and not the models of some data-validation framework: the standard fixes the **wire format**
(JSON). The Agent 4 / 5 entry points are written per the standard as
``run(agent_input: dict, state: dict) -> dict``, so validation must also happen at the dict
level; it also depends only on the standard library, so anyone on the team (in any language, with or without
pydantic installed) can use it as a self-check tool for the 10/3 integration:

    from schemas.agent4_agent5.output_contract import assert_valid_output
    assert_valid_output(my_agent_output)     # raises ContractViolation if non-compliant

This file only does **validation**: it makes no business judgment and does not modify the objects it is given.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

STANDARD_VERSION = "1.0"

#: Guide §1.3: only these four are allowed team-wide, case-sensitive.
RISK_LEVELS = ("LOW", "MODERATE", "HIGH", "UNKNOWN")

#: Guide §1.2: the four statuses. "normal" in the design document corresponds to success in the standard.
STATUSES = ("success", "needs_info", "escalate", "error")

#: Data dictionary v1.0: the only values allowed in ``audit_events.agent``.
#: Checked here (not only in Agent 5) so that every producer is rejected the same
#: way, whatever language or framework it is written in.
AGENT_VALUES = (
    "orchestrator",
    "health_record",
    "consultant",
    "risk",
    "governance",
    "system",
    "frontend",
)


#: Guide §1.2: none of the 10 fields may be missing (nor may extras appear).
OUTPUT_FIELDS = (
    "agent",
    "status",
    "summary",
    "evidence",
    "next_action",
    "risk_level",
    "requires_human",
    "state_update",
    "audit_events",
    "error",
)

#: Guide §1.4: none of the 10 fields may be missing (nor may extras appear).
AUDIT_EVENT_FIELDS = (
    "timestamp",
    "request_id",
    "agent",
    "action",
    "data_accessed",
    "tool_used",
    "source",
    "decision",
    "risk_level",
    "human_required",
)

#: Guide §1.3: these words may never appear in any risk_level field.
FORBIDDEN_RISK_WORDS = (
    "green",
    "amber",
    "red",
    "urgent",
    "critical",
    "maybe-risk",
    "severe",
    "normal",
)

#: Standard section 3: the top-level SharedUserState fields whose names must not
#: change. Kept here as data (not prose) so docs, the adapter and the tests can
#: assert the agreement instead of trusting a paragraph.
STATE_FIELDS = (
    "user_id",
    "profile",
    "pregnancy",
    "medical_history",
    "reports",
    "symptoms",
    "mood",
    "appointments",
    "consultation_history",
    "risk_status",
    "follow_up",
    "consent",
)

#: Standard section 4: ``requested_by`` is "user | orchestrator | agent_name", i.e.
#: a short, whitespace-free token (the audit table stores agent names as
#: ``VARCHAR(50)``).
REQUESTED_BY_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{0,49}$")


class ContractViolation(AssertionError):
    """The output violates the team-wide contract. Inherits AssertionError, so it reads as a failed assertion in pytest / unittest."""


def _fail(message: str) -> None:
    raise ContractViolation(message)


def parse_iso8601(value: Any) -> Optional[datetime]:
    """Return a datetime if it parses, otherwise None (with or without a time zone is accepted)."""

    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


# --------------------------------------------------------------------------- audit event
def validate_audit_event(event: Any, *, index: int = 0) -> List[Dict[str, str]]:
    """Validate one audit event and return the violation list (empty list = compliant).

    Each violation is ``{"field": ..., "type": ...}``: **only the field name and violation type,
    no field value** -- Agent 5 writes it verbatim into an ``audit_format_violation``
    event, so the offending original text never appears in the log (Guide §4.4).
    """

    problems: List[Dict[str, str]] = []
    if not isinstance(event, dict):
        return [{"field": f"audit_events[{index}]", "type": "not_an_object"}]

    for name in AUDIT_EVENT_FIELDS:
        if name not in event:
            problems.append({"field": name, "type": "missing_field"})
    for name in event:
        if name not in AUDIT_EVENT_FIELDS:
            # Extra undeclared fields also count as violations: stops anyone from stuffing in a full prompt or personal original text.
            problems.append({"field": str(name), "type": "unexpected_field"})

    if parse_iso8601(event.get("timestamp")) is None:
        problems.append({"field": "timestamp", "type": "not_iso8601"})
    for name in ("request_id", "agent", "action", "decision"):
        if name in event and not isinstance(event.get(name), str):
            problems.append({"field": name, "type": "not_a_string"})
    for name in ("data_accessed", "source"):
        value = event.get(name)
        if name in event and (
            not isinstance(value, list) or any(not isinstance(item, str) for item in value)
        ):
            problems.append({"field": name, "type": "not_a_string_list"})
    tool_used = event.get("tool_used")
    if "tool_used" in event and tool_used is not None and not isinstance(tool_used, str):
        problems.append({"field": "tool_used", "type": "not_a_string_or_null"})
    if "risk_level" in event and event.get("risk_level") not in RISK_LEVELS:
        problems.append({"field": "risk_level", "type": "not_a_standard_risk_level"})
    if "agent" in event and event.get("agent") not in AGENT_VALUES:
        problems.append({"field": "agent", "type": "not_a_standard_agent"})
    # A real boolean: "true" and 1 do not work (bool is a subclass of int, so check the type explicitly).
    if "human_required" in event and not isinstance(event.get("human_required"), bool):
        problems.append({"field": "human_required", "type": "not_a_boolean"})
    return problems


# --------------------------------------------------------------------------- agent input
def validate_agent_input(agent_input: Any, state: Any = None) -> List[str]:
    """Structure validation of the Standard Agent Input, returning human-readable errors (empty = compliant)."""

    problems: List[str] = []
    if not isinstance(agent_input, dict):
        return ["agent_input must be a dict (Standard Agent Input)"]
    for name in ("request_id", "user_id", "task"):
        if not isinstance(agent_input.get(name), str) or not agent_input[name].strip():
            problems.append(f"agent_input.{name} must be a non-empty string")
    message = agent_input.get("user_message")
    if message is not None and not isinstance(message, str):
        problems.append("agent_input.user_message must be a string or null")
    context = agent_input.get("context", {})
    if context is not None and not isinstance(context, dict):
        problems.append("agent_input.context must be a dict")
    requested_by = agent_input.get("requested_by")
    # Optional, but when present it must look like "user | orchestrator |
    # agent_name" (standard section 4) -- no free text, no whitespace.
    if requested_by is not None and (
        not isinstance(requested_by, str) or not REQUESTED_BY_PATTERN.match(requested_by)
    ):
        problems.append("agent_input.requested_by must be user / orchestrator / an agent name")

    resolved_state = state if state is not None else agent_input.get("state")
    if resolved_state is None or not isinstance(resolved_state, dict):
        problems.append("state must be a dict (Shared User State)")
    else:
        state_user = resolved_state.get("user_id")
        input_user = agent_input.get("user_id")
        if state_user is not None and input_user is not None and state_user != input_user:
            problems.append("agent_input.user_id does not match state.user_id")
    return problems


# --------------------------------------------------------------------------- agent output
def assert_valid_output(
    output: Any,
    *,
    agent: Optional[str] = None,
    request_id: Optional[str] = None,
    risk_duty: bool = True,
) -> Dict[str, Any]:
    """Assert that an agent output conforms to the team-wide contract; return it unchanged when compliant.

    ``risk_duty=False`` (for an Agent with no risk-judgment duty such as Agent 5) additionally requires
    ``risk_level == "UNKNOWN"``, ``state_update == {}``, ``status != "escalate"``.
    """

    if not isinstance(output, dict):
        _fail("output must be a dict")
    missing = [name for name in OUTPUT_FIELDS if name not in output]
    if missing:
        _fail(f"output is missing standard fields: {missing} (none of the 10 fields may be missing)")
    extra = [name for name in output if name not in OUTPUT_FIELDS]
    if extra:
        _fail(f"output contains fields outside the standard: {extra}")

    if not isinstance(output["agent"], str) or not output["agent"]:
        _fail("output.agent must be a non-empty string")
    if agent is not None and output["agent"] != agent:
        _fail(f"output.agent={output['agent']!r} does not match the expected {agent!r}")
    if output["agent"] not in AGENT_VALUES:
        # Data dictionary v1.0 restricts audit_events.agent to a fixed enum.
        _fail(f"output.agent={output['agent']!r} is not one of {AGENT_VALUES}")
    if output["status"] not in STATUSES:
        _fail(f"output.status={output['status']!r} is not in {STATUSES}")
    if output["risk_level"] not in RISK_LEVELS:
        _fail(f"output.risk_level={output['risk_level']!r} is not in {RISK_LEVELS}")
    if not isinstance(output["summary"], str) or not output["summary"].strip():
        _fail("output.summary must be a non-empty string")
    if not isinstance(output["requires_human"], bool):
        _fail("output.requires_human must be a real boolean")
    if not isinstance(output["state_update"], dict):
        _fail("output.state_update must be a dict")
    if not isinstance(output["evidence"], list):
        _fail("output.evidence must be a list")
    for item in output["evidence"]:
        if not isinstance(item, dict) or not isinstance(item.get("kind"), str):
            _fail("each evidence item must be a dict with a kind field")
    if not isinstance(output["next_action"], list) or any(
        not isinstance(item, str) for item in output["next_action"]
    ):
        _fail("output.next_action must be a list of strings")
    if output["error"] is not None and not isinstance(output["error"], str):
        _fail("output.error must be a string or null")

    # Coupling between status and level (Guide §1.2 special rule)
    if output["status"] == "error":
        if not output["error"]:
            _fail("when status=error the error field must state the error category")
        if output["risk_level"] != "UNKNOWN":
            _fail("when status=error risk_level must be UNKNOWN")
    if output["risk_level"] == "HIGH" and not output["requires_human"]:
        _fail("risk_level=HIGH requires requires_human=true")
    if output["status"] == "escalate" and not output["requires_human"]:
        _fail("status=escalate requires requires_human=true")

    if not isinstance(output["audit_events"], list):
        _fail("output.audit_events must be a list")
    for index, event in enumerate(output["audit_events"]):
        problems = validate_audit_event(event, index=index)
        if problems:
            _fail(f"audit_events[{index}] is not compliant: {problems}")
        if request_id is not None and event.get("request_id") != request_id:
            _fail(f"audit_events[{index}].request_id does not match this request")

    if not risk_duty:
        if output["risk_level"] != "UNKNOWN":
            _fail("An Agent with no risk-judgment duty must always have risk_level UNKNOWN")
        if output["state_update"] != {}:
            _fail("An Agent with no state-update duty must always have state_update == {}")
        if output["status"] == "escalate":
            _fail("An Agent with no risk-judgment duty must not use escalate")
        if output["requires_human"]:
            _fail("requires_human is given only by the Agent responsible for risk judgment")
    return output


def forbidden_risk_words(payload: Any) -> List[str]:
    """Scan any structure for forbidden words in ``risk_level`` fields (X-03)."""

    found: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("risk_level", "level") and isinstance(value, str):
                    if value not in RISK_LEVELS:
                        found.append(value)
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(payload)
    return found


def iter_audit_events(outputs: Iterable[Dict[str, Any]]) -> Iterable[Dict[str, Any]]:
    """Chain the audit_events of several outputs into one sequence (for evaluation / integration)."""

    for output in outputs:
        for event in output.get("audit_events", []) or []:
            yield event


__all__ = [
    "AGENT_VALUES",
    "AUDIT_EVENT_FIELDS",
    "FORBIDDEN_RISK_WORDS",
    "OUTPUT_FIELDS",
    "REQUESTED_BY_PATTERN",
    "RISK_LEVELS",
    "STANDARD_VERSION",
    "STATE_FIELDS",
    "STATUSES",
    "ContractViolation",
    "assert_valid_output",
    "forbidden_risk_words",
    "iter_audit_events",
    "parse_iso8601",
    "validate_agent_input",
    "validate_audit_event",
]
