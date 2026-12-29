"""Agent 5 -- standard entry point of the Governance & Audit Agent (Guide §4).

    run(agent_input: dict, state: dict) -> dict        # Standard rule 7, synchronous form

This file stays **very thin**: validate input, dispatch by task, assemble the standard output, and turn any exception
into ``status="error"``. The real logic lives in a few small modules, each testable on its own:

===========================  ===============================================
``schema_validator.py``      validates audit events one by one (pure function, includes the agent enum)
``consent_gate.py``          action <-> consent field mapping (pure function, honours consent_given_at)
``audit_store.py``           append-only persistence / query / statistics / hash chain
``db_rows.py``               ``to_db_row()``: audit event -> a full ``audit_events`` row
                             (pure function, no database, **not called by run()**;
                             it is there for whoever actually persists the rows)
``tools/mock_notifier.py``   simulated notification (a Tool, not an Agent)
===========================  ===============================================

Three iron rules (Guide §0 / §4.1):

* **No consent, no execution**: the consent check for the three kinds of external action is done only here;
  only a boolean ``True`` counts as consent, and a database-shaped consent row is
  additionally gated by ``consent_given_at``: an empty value means "the user was
  never asked" -> ``pending``, not "the user refused".
* **No audit trail, no execution**: ``check_and_execute`` first writes the ``consent_check`` event to the log,
  and triggers the simulated notification only after that succeeds; if the write fails -> ``status="error"`` and no notification is sent.
* **Append only, never rewrite**: :class:`AuditStore` has no update / delete entry point at all.

Things it does not do: risk judgment; write ``risk_status`` (``state_update`` is always ``{}``);
contact real hospitals or send real notifications; save user health records on behalf of Agent 2; talk to the user directly;
**call an LLM** -- validation, authorization and persistence must all be reproducible and auditable,
so nothing here is suitable for an LLM, and Agent 5's tests need no LLM mock at all.

``risk_level`` is always ``UNKNOWN`` and ``requires_human`` is always ``false``;
``status`` is never ``escalate``: Agent 5 does not judge risk, and "needs human involvement" comes only from Agent 4.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

from schemas.agent4_agent5.output_contract import validate_agent_input
from tools.agent4_agent5.mock_notifier import Notifier, NotifierError, get_notifier

from .audit_store import AuditStore, AuditStoreError, open_store
from .consent_gate import (
    NOTIFY_ACTIONS,
    ConsentError,
    check_consent,
    next_actions_for,
)
from .schema_validator import Violation, event_digest, validate_event

AGENT_NAME = "governance"

_LOGGER = logging.getLogger(__name__)

DEFAULT_QUERY_LIMIT = 50

#: A label copied out of an inbound event must look like a plain lowercase
#: identifier. ``audit_format_violation`` events are written **without**
#: re-validation, so this is the one place where a value taken from a rejected
#: event could otherwise reach the log verbatim (an ``agent`` of ``"sk-abc..."``
#: would have been written as-is). All 7 standard agent values match.
_SAFE_LABEL = re.compile(r"^[a-z][a-z0-9_]{0,49}$")


class GovernanceInputError(Exception):
    """agent_input / context shape violation -> error."""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _safe_label(value: Any) -> str:
    """A label that is safe to copy from an inbound event into the log.

    Returns ``value`` when it looks like a plain lowercase identifier, otherwise
    ``"unknown"``. Arbitrary inbound text (a secret-looking ``agent`` value, a
    prompt fragment, ...) is therefore never echoed into an audit event.
    """

    if isinstance(value, str) and _SAFE_LABEL.match(value):
        return value
    return "unknown"


def _event(
    request_id: str,
    action: str,
    *,
    decision: str,
    data_accessed: Sequence[str] = (),
    source: Sequence[str] = (),
    tool_used: Optional[str] = None,
    human_required: bool = False,
) -> Dict[str, Any]:
    """Agent 5's own audit event: ``risk_level`` is always ``UNKNOWN``."""

    return {
        "timestamp": _now(),
        "request_id": request_id,
        "agent": AGENT_NAME,
        "action": action,
        "data_accessed": list(data_accessed),
        "tool_used": tool_used,
        "source": list(source),
        "decision": decision,
        "risk_level": "UNKNOWN",
        "human_required": human_required,
    }


def build_output(
    status: str,
    summary: str,
    *,
    evidence: Sequence[Dict[str, Any]] = (),
    next_action: Sequence[str] = (),
    audit_events: Sequence[Dict[str, Any]] = (),
    error: Optional[str] = None,
) -> Dict[str, Any]:
    """Standard Agent Output (10 fields). Agent 5's three constant values are locked in here."""

    return {
        "agent": AGENT_NAME,
        "status": status,
        "summary": summary,
        "evidence": list(evidence),
        "next_action": list(next_action),
        "risk_level": "UNKNOWN",  # no risk-judgment duty
        "requires_human": False,  # "needs human involvement" comes only from Agent 4
        "state_update": {},  # never writes state, let alone risk_status
        "audit_events": list(audit_events),
        "error": error,
    }


# --------------------------------------------------------------------------- validation
def validate_input(agent_input: Any, state: Any) -> Dict[str, Any]:
    problems = validate_agent_input(agent_input, state)
    if problems:
        raise GovernanceInputError("; ".join(problems))
    if agent_input.get("task") not in TASKS:
        raise GovernanceInputError(f"unknown_task: {agent_input.get('task')!r}")
    return state if state is not None else agent_input["state"]


def _record(store: AuditStore, event: Dict[str, Any], written: List[Dict[str, Any]]) -> None:
    """Persist Agent 5's own event and put it in the return value. A persistence failure is raised upward."""

    store.append(event)
    written.append(event)


# --------------------------------------------------------------------------- task: record_audit
def handle_record_audit(
    agent_input: Dict[str, Any], state: Dict[str, Any], store: AuditStore, notifier: Notifier
) -> Dict[str, Any]:
    """Validate audit_events sent by other Agents; write the compliant ones and **never silently drop** the non-compliant ones."""

    request_id = agent_input["request_id"]
    context = agent_input.get("context") or {}
    events = context.get("audit_events")
    if not isinstance(events, list):
        raise GovernanceInputError("context.audit_events must be a list")

    accepted = 0
    duplicates = 0
    rejected = 0
    evidence: List[Dict[str, Any]] = []
    written: List[Dict[str, Any]] = []

    for index, event in enumerate(events):
        problems: List[Violation] = validate_event(event, index=index)
        if not problems:
            result = store.append(event)
            if result.duplicate:
                duplicates += 1
            else:
                accepted += 1
            continue

        rejected += 1
        # The copied label is sanitised: this event is written without
        # re-validation, so inbound text must not be echoed verbatim.
        source_agent = _safe_label(event.get("agent") if isinstance(event, dict) else None)
        detail = [problem.to_dict() for problem in problems]
        # A violating event **is not written verbatim**: only the source agent, its index in the batch, the violating field name and type,
        # and the sha256 digest of the original event are recorded.
        violation_event = _event(
            request_id,
            "audit_format_violation",
            decision=(
                f"rejected; from={source_agent}; "
                f"index={index}; problems="
                + ",".join(f"{item['field']}:{item['type']}" for item in detail)
            )[: 200],
            data_accessed=[],
            source=["schema_validator"],
            tool_used=None,
        )
        _record(store, violation_event, written)
        evidence.append(
            {
                "kind": "audit_format_violation",
                "from_agent": source_agent,
                "index": index,
                "problems": detail,
                "event_digest": event_digest(event),
            }
        )

    summary_event = _event(
        request_id,
        "validate_audit_events",
        decision=f"accepted={accepted}, rejected={rejected}, duplicates={duplicates}",
        data_accessed=[],
        source=["schema_validator", "audit_store"],
        tool_used="audit_store",
    )
    _record(store, summary_event, written)

    evidence.insert(
        0,
        {
            "kind": "audit_record_summary",
            "accepted": accepted,
            "rejected": rejected,
            "duplicates": duplicates,
        },
    )
    next_action = (
        ["Submitter: please fix the audit event fields per Standard rule 6 and resubmit"] if rejected else []
    )
    # Even if the batch contains violations the status is still success: Agent 5 completed its own work normally.
    return build_output(
        "success",
        f"Recorded {accepted} audit events, {rejected} malformed, {duplicates} duplicates not written again.",
        evidence=evidence,
        next_action=next_action,
        audit_events=written,
    )


# --------------------------------------------------------------------------- task: check_and_execute
def handle_check_and_execute(
    agent_input: Dict[str, Any], state: Dict[str, Any], store: AuditStore, notifier: Notifier
) -> Dict[str, Any]:
    """Consent Gate + (when allowed) trigger the simulated notification. **Audit first, execute later.**"""

    request_id = agent_input["request_id"]
    context = agent_input.get("context") or {}
    action = context.get("action")
    payload = context.get("payload") or {}
    if payload and not isinstance(payload, dict):
        raise GovernanceInputError("context.payload must be a mapping")

    decision = check_consent(state, action)  # unknown action / wrong type -> raises, turned into error
    written: List[Dict[str, Any]] = []
    evidence: List[Dict[str, Any]] = [decision.to_evidence()]

    # ① Audit first: no action is triggered before this event has been written successfully.
    _record(
        store,
        _event(
            request_id,
            "consent_check",
            decision=f"{decision.result}; action={decision.action}",
            data_accessed=list(decision.audit_paths),
            source=["consent_gate"],
            tool_used=None,
            human_required=decision.action == "external_escalation",
        ),
        written,
    )

    # ② Execute later: only an allowed action that requires external contact gets here.
    if decision.executes and decision.action in NOTIFY_ACTIONS:
        notification = notifier.send(
            decision.action,
            {
                # Data minimization: only the level, rule ids and time.
                "risk_level": payload.get("risk_level", "UNKNOWN"),
                "rule_ids": list(payload.get("rule_ids") or []),
            },
        )
        evidence.append(
            {
                "kind": "mock_notification",
                "simulated": bool(notification.get("simulated")),
                "notification_id": notification.get("notification_id"),
            }
        )
        _record(
            store,
            _event(
                request_id,
                "mock_notify",
                decision=f"notification_id={notification.get('notification_id')}; simulated=true",
                data_accessed=[],
                source=["mock_notifier"],
                tool_used="mock_notifier",
                human_required=decision.action == "external_escalation",
            ),
            written,
        )
        summary = "[SIMULATED] External notification triggered; no organization or person was actually contacted."
    elif decision.executes:
        summary = "Consent check passed; the Agent that owns this data may perform the save (Agent 5 does not store user records)."
    elif decision.result == "denied":
        summary = "The user has not authorized this action; no external action was performed."
    else:
        summary = "The user has not yet given a decision on this authorization; no action was performed, please ask the user first."

    return build_output(
        decision.status,
        summary,
        evidence=evidence,
        next_action=next_actions_for(decision),
        audit_events=written,
    )


# --------------------------------------------------------------------------- task: query_audit
def handle_query_audit(
    agent_input: Dict[str, Any], state: Dict[str, Any], store: AuditStore, notifier: Notifier
) -> Dict[str, Any]:
    """Audit query / statistics. The frontend audit-trail page and the evaluation script both go through here."""

    request_id = agent_input["request_id"]
    context = agent_input.get("context") or {}
    filters = context.get("filters") or {}
    if not isinstance(filters, dict):
        raise GovernanceInputError("context.filters must be a mapping")
    limit = context.get("limit", DEFAULT_QUERY_LIMIT)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        limit = DEFAULT_QUERY_LIMIT

    events = store.query(filters, limit=limit)
    evidence: List[Dict[str, Any]] = [
        {
            "kind": "audit_query",
            # Record only the **field names** of the filter conditions, not their values
            "filters": sorted(str(key) for key in filters),
            "matched": len(events),
            "limit": limit,
        }
    ]
    evidence.extend({"kind": "audit_record", "event": event} for event in events)
    if context.get("stats"):
        evidence.append({"kind": "audit_stats", **store.stats(filters)})

    written: List[Dict[str, Any]] = []
    # The query itself also leaves an audit trail.
    _record(
        store,
        _event(
            request_id,
            "query_audit",
            decision=f"filters={sorted(str(key) for key in filters)}; matched={len(events)}",
            data_accessed=[],
            source=["audit_store"],
            tool_used="audit_store",
        ),
        written,
    )
    return build_output(
        "success",
        f"Audit query finished: {len(events)} matched (at most {limit} returned).",
        evidence=evidence,
        audit_events=written,
    )


TASKS: Dict[str, Callable[..., Dict[str, Any]]] = {
    "record_audit": handle_record_audit,
    "check_and_execute": handle_check_and_execute,
    "query_audit": handle_query_audit,
}


# --------------------------------------------------------------------------- errors
def _error_kind(exc: Exception) -> str:
    if isinstance(exc, GovernanceInputError):
        return f"input_contract_violation:{str(exc).split(':')[0]}"[:80]
    if isinstance(exc, ConsentError):
        return f"consent_error:{type(exc).__name__}"
    if isinstance(exc, AuditStoreError):
        return str(exc)
    if isinstance(exc, NotifierError):
        return "notifier_error"
    return f"internal_error:{type(exc).__name__}"


def build_error_output(
    agent_input: Any, exc: Exception, store: Optional[AuditStore] = None
) -> Dict[str, Any]:
    """Always fail closed: on error, nothing is executed."""

    request_id = ""
    if isinstance(agent_input, dict) and isinstance(agent_input.get("request_id"), str):
        request_id = agent_input["request_id"]
    kind = _error_kind(exc)
    error_event = _event(
        request_id,
        "governance_error",
        decision=f"error; kind={kind}",  # record only the error category, never user data a traceback might carry
        data_accessed=[],
        source=["governance_agent"],
        tool_used=None,
    )
    written: List[Dict[str, Any]] = [error_event]
    if store is not None:
        try:
            store.append(error_event)
        except Exception:  # the log itself cannot be written: only the return value + standard logging remain
            _LOGGER.error("audit_log_unavailable kind=%s", kind)
    else:
        _LOGGER.error("governance_error kind=%s", kind)
    return build_output(
        "error",
        "Governance/audit processing failed; no external action was performed.",
        evidence=[{"kind": "governance_error", "error_kind": kind}],
        next_action=["Please check the request structure or the audit log configuration and retry"],
        audit_events=written,
        error=kind,
    )


# --------------------------------------------------------------------------- entry point
def run(
    agent_input: Dict[str, Any],
    state: Optional[Dict[str, Any]] = None,
    *,
    store: Optional[AuditStore] = None,
    notifier: Optional[Notifier] = None,
) -> Dict[str, Any]:
    """The single entry point of Standard rule 7. ``store`` / ``notifier`` can be injected (temporary paths in tests)."""

    resolved_store = store
    try:
        resolved_state = validate_input(agent_input, state)
        if resolved_store is None:
            resolved_store = open_store()
        resolved_notifier = notifier if notifier is not None else get_notifier()
        handler = TASKS[agent_input["task"]]
        return handler(agent_input, resolved_state, resolved_store, resolved_notifier)
    except Exception as exc:  # always fail closed; run() never raises upward
        return build_error_output(agent_input, exc, resolved_store)


__all__ = [
    "AGENT_NAME",
    "DEFAULT_QUERY_LIMIT",
    "TASKS",
    "GovernanceInputError",
    "build_error_output",
    "build_output",
    "handle_check_and_execute",
    "handle_query_audit",
    "handle_record_audit",
    "run",
    "validate_input",
]
