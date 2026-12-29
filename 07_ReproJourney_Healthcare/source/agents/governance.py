"""Project-contract adapter for Agent 5 and the PostgreSQL audit repository."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agents.agent5.governance.agent import run as governance_run
from agents.agent5.governance.schema_validator import validate_event
from repositories.audit_repo import AuditRepository
from schemas.agent_io import AgentInput, AgentOutput
from schemas.shared_state import SharedUserState


def _as_dict(value: Any) -> dict:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return dict(value or {})


def _persist_events(agent_input: dict, state: dict, events: list[dict]) -> None:
    """Mirror newly recorded JSONL events to the existing audit_events table."""
    if not events:
        return

    repo = AuditRepository()
    pregnancy = state.get("pregnancy") or {}
    context = agent_input.get("context") or {}
    session_id = context.get("session_id")
    try:
        session_id = UUID(str(session_id)) if session_id else None
    except (TypeError, ValueError):
        session_id = None
    user_id = agent_input.get("user_id")

    accepted = []
    if agent_input.get("task") == "record_audit":
        for index, event in enumerate(context.get("audit_events") or []):
            if isinstance(event, dict) and not validate_event(event, index=index):
                accepted.append(event)

    for event in [*accepted, *events]:
        decision = str(event.get("decision") or "")[:255]
        # record_audit may be retried; keep the existing table free of duplicates.
        existing = repo.query_one(
            """SELECT event_id FROM audit_events
               WHERE request_id = %s AND agent = %s AND action = %s AND decision = %s
               LIMIT 1""",
            (event["request_id"], event["agent"], event["action"], decision),
        )
        if existing:
            continue
        repo.insert({
            **event,
            "decision": decision,
            "user_id": user_id,
            "pregnancy_id": pregnancy.get("pregnancy_id"),
            "session_id": session_id,
            "agent_version": "v1.0",
        })


def run(agent_input: AgentInput, state: SharedUserState) -> AgentOutput:
    """Translate project models, run Agent 5, and persist its audit trail to PostgreSQL."""
    raw_input = agent_input.model_dump(mode="json")
    raw_state = _as_dict(state)
    result = governance_run(raw_input, raw_state)
    try:
        if result.get("status") != "error":
            _persist_events(raw_input, raw_state, result.get("audit_events", []))
    except Exception:
        # The JSONL record may already exist. Report the DB mirror failure so callers
        # do not mistake a partially persisted governance action for full success.
        result = {
            **result,
            "status": "error",
            "summary": "Audit database persistence failed; governance processing did not complete.",
            "error": "audit_database_persistence_failed",
        }
    return AgentOutput.model_validate(result)
