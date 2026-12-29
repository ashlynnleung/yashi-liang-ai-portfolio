"""Read-only audit views for the auditor console.

Backed by what already exists: Agent 5's hash-chained JSONL store (query / stats / verify_chain) and the
database mirror (`audit_events`, which also holds Agent 2's events) plus proposal status rows
(`pending_updates`, no values). What leaves this module is decisions and data-access PATHS only:
never health values, user ids, session ids or names.

Every read leaves its own `query_audit` event (same rule as Agent 5's query_audit task).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from agents.agent5.governance.audit_store import AuditStore, AuditStoreError, open_store
from repositories.audit_repo import AuditRepository
from repositories.pending_update_repo import PendingUpdateRepository
from schemas.agent4_agent5.output_contract import parse_iso8601

MAX_LIMIT = 500
KNOWN_GAPS = [
    "Events from Agent 2 are stored in the database only; the hash chain covers the governance log "
    "(Agents 3, 4, 5 and the orchestrator).",
]
_SAFE_EVENT_FIELDS = ("timestamp", "request_id", "agent", "action", "data_accessed", "tool_used",
                      "source", "decision", "risk_level", "human_required")


class AuditViewError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _store() -> AuditStore:
    return open_store()


def _clean_filters(**raw: Any) -> dict:
    filters = {k: v for k, v in raw.items() if v not in (None, "")}
    for name in ("since", "until"):
        if name in filters and parse_iso8601(filters[name]) is None:
            raise AuditViewError("bad_time", f"{name} must be an ISO-8601 time.", 422)
    return filters


def _trace(store: AuditStore, action: str, decision: str) -> None:
    """Each audit read is itself audited. If that cannot be written, the read is refused (audit first)."""
    event = {
        "timestamp": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "request_id": f"req_audit_{uuid.uuid4().hex[:10]}", "agent": "governance", "action": action,
        "data_accessed": [], "tool_used": "audit_store", "source": ["audit_api"], "decision": decision[:180],
        "risk_level": "UNKNOWN", "human_required": False}
    try:
        store.append(event)
    except AuditStoreError as exc:
        raise AuditViewError("audit_unavailable", "The audit log could not record this query.", 503) from exc


def record_event(action: str, decision: str) -> None:
    """Write one governance event (e.g. a demo-mode sign-in) to the audit log. Raises AuditViewError if it cannot."""
    _trace(_store(), action, decision)


def _public(event: dict) -> dict:
    return {k: event.get(k) for k in _SAFE_EVENT_FIELDS}


def events(*, request_id=None, agent=None, risk_level=None, action=None, since=None, until=None,
           human_required: Optional[bool] = None, limit: int = 100) -> dict:
    filters = _clean_filters(request_id=request_id, agent=agent, risk_level=risk_level, action=action,
                             since=since, until=until)
    limit = max(1, min(int(limit), MAX_LIMIT))
    store = _store()
    found = store.query(filters, limit=-1)
    if human_required:
        found = [e for e in found if e.get("human_required") is True]
    matched = len(found)
    page = [_public(e) for e in reversed(found)][:limit]  # newest first
    _trace(store, "query_audit", f"filters={sorted(filters)}; matched={matched}; via=audit_api")
    return {"matched": matched, "returned": len(page), "limit": limit, "events": page}


def stats(**filters: Any) -> dict:
    clean = _clean_filters(**filters)
    store = _store()
    result = store.stats(clean)
    _trace(store, "query_audit", f"stats; filters={sorted(clean)}; total={result['total']}")
    return result


def integrity() -> dict:
    store = _store()
    status = store.verify_chain()
    _trace(store, "verify_audit_chain", f"ok={status.ok}; checked={status.checked}")
    return {"ok": status.ok, "records_checked": status.checked, "broken_seq": status.broken_seq,
            "problem": status.problem, "skipped_lines": list(status.skipped_lines)}


def consents() -> dict:
    store = _store()
    found = store.query({"action": "consent_check"}, limit=-1)
    rows, counts = [], {"allowed": 0, "denied": 0, "pending": 0}
    for e in reversed(found):
        result = str(e.get("decision", "")).split(";")[0].strip()
        if result in counts:
            counts[result] += 1
        rows.append({**_public(e), "result": result})
    _trace(store, "query_audit", f"consents; total={len(rows)}")
    return {"counts": counts, "events": rows}


def request_trace(request_id: str) -> dict:
    """One request across the governance log, the database mirror and its proposal rows."""
    if not request_id or len(request_id) > 255:
        raise AuditViewError("bad_id", "Invalid request id.", 422)
    store = _store()
    merged: dict[tuple, dict] = {}
    for e in store.query({"request_id": request_id}, limit=-1):
        item = {**_public(e), "source_store": "governance_log"}
        merged[(e.get("agent"), e.get("action"), e.get("decision"))] = item
    for r in AuditRepository().get_by_request_id(request_id):
        key = (r["agent"], r["action"], r["decision"])
        if key in merged:
            continue
        merged[key] = {
            "timestamp": r["timestamp"].isoformat(), "request_id": r["request_id"], "agent": r["agent"],
            "action": r["action"], "data_accessed": list(r["data_accessed"] or []), "tool_used": r["tool_used"],
            "source": list(r["source"] or []), "decision": r["decision"], "risk_level": r["risk_level"],
            "human_required": r["human_required"], "source_store": "database"}
    ordered = sorted(merged.values(), key=lambda x: str(x["timestamp"]))
    proposals = [{"target_table": p["target_table"], "operation_type": p["operation_type"],
                  "status": p["status"], "created_at": p["created_at"].isoformat(),
                  "confirmed_at": p["confirmed_at"].isoformat() if p["confirmed_at"] else None,
                  "change_category": p["change_category"]}
                 for p in PendingUpdateRepository().get_pending_by_request_id_any_status(request_id)]
    _trace(store, "query_audit", f"request_trace; events={len(ordered)}")
    return {"request_id": request_id, "events": ordered, "proposals": proposals,
            "sources": {"governance_log": sum(1 for e in ordered if e["source_store"] == "governance_log"),
                        "database": sum(1 for e in ordered if e["source_store"] == "database")},
            "known_gaps": KNOWN_GAPS}
