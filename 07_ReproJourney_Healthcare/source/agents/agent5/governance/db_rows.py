"""Agent 5 -- ``audit_events`` table rows (alignment gap G6).

Pure translation from a standard 10-field audit event to a complete row of the
``audit_events`` table described by the data dictionary (schema v1.0, 23 columns).

Why this file exists
--------------------
The standard fixes the audit *event* at 10 fields and that contract must not
change; the database table needs 23. :func:`to_db_row` bridges the two **without
touching a database**, so it can be unit tested in isolation and so a caller (the
real orchestrator, or a loader) can hand the resulting rows straight to an insert.

Design rules, all of them deliberate
------------------------------------
* **Pure.** No file, no network, no database, no clock and no randomness: the row
  is a function of ``(event, agent_input, state)`` only. The same input always
  produces the same row, which is what makes it testable and replayable.
* **Never fabricate ids.** ``event_id`` has a ``gen_random_uuid()`` default in the
  table, so it stays ``None`` unless the caller supplies one. A row for an event
  whose parent is unknown keeps ``parent_event_id = None`` instead of inventing a
  link. ``related_entity_id`` is only filled when the event itself points at an
  entity.
* **Never invent data.** Every optional column is either taken from the caller's
  ``context``, derived from a field that is already in the event
  (``data_accessed``), or ``None``.
* **Timestamps come from the event.** ``created_at`` mirrors the event timestamp
  instead of reading the clock, so two calls return the same row.

This module is **not** called by ``record_audit``: ``AuditStore`` (JSONL) stays
the offline/test backend and the standard output keeps its exact shape. Callers
that need rows for the real table import :func:`to_db_row` directly.

Standard library only -- Agent 5 must run with nothing but PyYAML installed.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

from schemas.agent4_agent5.output_contract import parse_iso8601

#: The ``audit_events`` columns of the data dictionary, in table order.
#: ``to_db_row()`` always returns a mapping with exactly these keys.
AUDIT_EVENT_COLUMNS: Tuple[str, ...] = (
    "event_id",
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
    "user_id",
    "pregnancy_id",
    "session_id",
    "parent_event_id",
    "related_entity_type",
    "related_entity_id",
    "retention_until",
    "is_archived",
    "archived_at",
    "agent_version",
    "schema_version",
    "created_at",
)

#: Data dictionary default for ``schema_version``.
SCHEMA_VERSION = "v1.0"

#: Version written when the caller does not say which build produced the event.
DEFAULT_AGENT_VERSION = "v1.0"

#: Retention policy placeholder (7 years). The data dictionary defines the column
#: but not a value, so the caller can override it per request with
#: ``context["retention_days"]``. Confirm the real policy with the team.
DEFAULT_RETENTION_DAYS = 2555

#: Entity types derived from a ``data_accessed`` path that carries an id in
#: brackets, e.g. ``reports[rep_001].extracted_data.systolic_bp``.
_INDEXED_ENTITY_PREFIXES: Tuple[Tuple[str, str], ...] = (
    ("reports[", "report"),
    ("symptoms[", "symptom"),
    ("medical_history[", "medical_history"),
)

#: Entity types derived from the first segment of a dotted ``data_accessed`` path.
_NAMED_ENTITY_TYPES: Dict[str, str] = {
    "pregnancy": "pregnancy",
    "risk_status": "risk_status",
    "consent": "consent",
    "follow_up": "follow_up",
}

#: The 10 fields fixed by the standard Agent Output / Audit Event contract.
STANDARD_EVENT_FIELDS: Tuple[str, ...] = (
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


class DbRowError(ValueError):
    """The caller handed in something that cannot be a row (not a mapping)."""


def _text(value: Any) -> Optional[str]:
    """``str`` value as-is, otherwise ``None`` (ids are never stringified)."""

    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _entity_from_path(path: Any, pregnancy_id: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """``(related_entity_type, related_entity_id)`` for one ``data_accessed`` path.

    ``reports[rep_001].extracted_data.systolic_bp`` -> ``("report", "rep_001")``;
    ``pregnancy.gestational_week``                 -> ``("pregnancy", <pregnancy_id>)``;
    anything unrecognised                          -> ``(None, None)``.
    """

    text = _text(path)
    if text is None:
        return None, None

    for prefix, entity_type in _INDEXED_ENTITY_PREFIXES:
        if text.startswith(prefix):
            closing = text.find("]", len(prefix))
            if closing == -1:
                return entity_type, None
            return entity_type, _text(text[len(prefix) : closing])

    head = text.split(".", 1)[0]
    named_type = _NAMED_ENTITY_TYPES.get(head)
    if named_type is None:
        return None, None
    entity_type = named_type
    if entity_type == "pregnancy":
        # The pregnancy row itself is the entity the path belongs to.
        return entity_type, pregnancy_id
    return entity_type, None


def _retention_days(context: Dict[str, Any]) -> int:
    """Retention window in days: ``context["retention_days"]`` or the default."""

    raw = context.get("retention_days")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return DEFAULT_RETENTION_DAYS
    return raw


def _retention_until(timestamp: Any, days: int) -> Optional[str]:
    """``DATE`` value (``YYYY-MM-DD``) computed from the event timestamp."""

    stamp = parse_iso8601(timestamp)
    if stamp is None:
        return None
    return (stamp.date() + timedelta(days=days)).isoformat()


# --------------------------------------------------------------------------- entry points
def to_db_row(
    event: Any,
    agent_input: Any = None,
    state: Any = None,
) -> Dict[str, Any]:
    """Build one complete ``audit_events`` row from a standard audit event.

    Call ``schema_validator.validate_event()`` first: this function only
    translates, it does not decide whether an event is acceptable. For a mapping
    it is total -- missing optional values simply become ``None`` -- and it never
    mutates any of its three arguments.

    Column sources:

    ==========================  ==================================================
    the 10 standard fields      copied from ``event``
    ``user_id``                 ``agent_input["user_id"]`` then ``state["user_id"]``
    ``pregnancy_id``            ``state["pregnancy"]["pregnancy_id"]``
    ``session_id``              ``agent_input["context"]["session_id"]`` then
                                ``state["session_id"]``
    ``parent_event_id``         ``agent_input["context"]["parent_event_id"]``
    ``related_entity_type/id``  ``context`` override, else derived from the first
                                ``data_accessed`` path (see ``_entity_from_path``)
    ``retention_until``         event date + ``context["retention_days"]``
                                (default :data:`DEFAULT_RETENTION_DAYS`)
    ``agent_version``           ``context["agent_version"]``, else ``"v1.0"``
    ``is_archived``             ``False``; ``archived_at`` stays ``None``
    ``schema_version``          :data:`SCHEMA_VERSION`
    ``created_at``              the event's own ``timestamp``
    ``event_id``                ``context["event_id"]``, else ``None`` (the table
                                default is ``gen_random_uuid()``)
    ==========================  ==================================================
    """

    if not isinstance(event, dict):
        raise DbRowError(f"event_not_a_mapping: {type(event).__name__}")

    inputs: Dict[str, Any] = agent_input if isinstance(agent_input, dict) else {}
    shared: Dict[str, Any] = state if isinstance(state, dict) else {}
    context_raw = inputs.get("context")
    context: Dict[str, Any] = context_raw if isinstance(context_raw, dict) else {}

    pregnancy_raw = shared.get("pregnancy")
    pregnancy: Dict[str, Any] = pregnancy_raw if isinstance(pregnancy_raw, dict) else {}
    pregnancy_id = _text(pregnancy.get("pregnancy_id"))

    accessed_raw = event.get("data_accessed")
    data_accessed: List[Any] = list(accessed_raw) if isinstance(accessed_raw, list) else []

    related_type = _text(context.get("related_entity_type"))
    related_id = _text(context.get("related_entity_id"))
    if related_type is None and related_id is None:
        for path in data_accessed:
            related_type, related_id = _entity_from_path(path, pregnancy_id)
            if related_type is not None:
                break

    timestamp = event.get("timestamp")
    user_id = _text(inputs.get("user_id")) or _text(shared.get("user_id"))

    return {
        "event_id": _text(context.get("event_id")),
        "timestamp": timestamp if isinstance(timestamp, str) else None,
        "request_id": _text(event.get("request_id")) or "",
        "agent": _text(event.get("agent")) or "",
        "action": _text(event.get("action")) or "",
        "data_accessed": data_accessed,
        "tool_used": _text(event.get("tool_used")),
        "source": list(event["source"]) if isinstance(event.get("source"), list) else [],
        "decision": _text(event.get("decision")),
        "risk_level": _text(event.get("risk_level")) or "UNKNOWN",
        "human_required": event.get("human_required") is True,
        "user_id": user_id,
        "pregnancy_id": pregnancy_id,
        "session_id": _text(context.get("session_id")) or _text(shared.get("session_id")),
        "parent_event_id": _text(context.get("parent_event_id")),
        "related_entity_type": related_type,
        "related_entity_id": related_id,
        "retention_until": _retention_until(timestamp, _retention_days(context)),
        "is_archived": False,
        "archived_at": None,
        "agent_version": _text(context.get("agent_version")) or DEFAULT_AGENT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "created_at": timestamp if isinstance(timestamp, str) else None,
    }


def to_db_rows(
    events: Any,
    agent_input: Any = None,
    state: Any = None,
) -> List[Dict[str, Any]]:
    """``to_db_row()`` for a whole batch (``None`` becomes an empty list)."""

    if events is None:
        return []
    if not isinstance(events, (list, tuple)):
        raise DbRowError(f"events_not_a_sequence: {type(events).__name__}")
    return [to_db_row(event, agent_input, state) for event in events]


def missing_columns(row: Any) -> Tuple[str, ...]:
    """Columns of :data:`AUDIT_EVENT_COLUMNS` that ``row`` does not provide.

    Always empty for :func:`to_db_row` output -- kept so a caller can assert
    completeness of a row that was put together somewhere else.
    """

    if not isinstance(row, dict):
        return AUDIT_EVENT_COLUMNS
    return tuple(name for name in AUDIT_EVENT_COLUMNS if name not in row)


__all__ = [
    "AUDIT_EVENT_COLUMNS",
    "DEFAULT_AGENT_VERSION",
    "DEFAULT_RETENTION_DAYS",
    "SCHEMA_VERSION",
    "STANDARD_EVENT_FIELDS",
    "DbRowError",
    "missing_columns",
    "to_db_row",
    "to_db_rows",
]
