"""Clinician hand-off workflow: consent -> FHIR bundle -> gateway -> stored snapshot -> short reply.

Rules kept from the rest of the project:
* the patient decides (this is only called from the patient's own request);
* consent is checked through Agent 5 first and audited, "no consent, no send";
* only user-confirmed data is shared (see schemas/fhir_handoff.py);
* nothing real leaves the machine: the only gateway is the mock one;
* a failure never pretends success: errors carry a code and an HTTP status.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from agents import governance as agent5
from config import settings
from repositories.handoff_repo import HandoffAlreadyReplied, HandoffNotFound, HandoffRepository
from repositories.risk_repo import RiskRepository
from repositories.state_loader import StateLoadError, UserNotFoundError, get_shared_state
from schemas.agent_io import AgentInput
from schemas.fhir_handoff import (build_bundle, pseudonym, reply_communication, shared_items,
                                  summarize_bundle)
from tools.clinician_gateway import GatewayError, get_gateway

logger = logging.getLogger(__name__)

REPLY_LABEL = "Short note from a clinician. Not a diagnosis or prescription."
MAX_NOTE = 1000


class HandoffError(Exception):
    """Carries a stable error code and the HTTP status the API should answer with."""

    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _consent(user_id: str, state, request_id: str, risk: dict) -> str:
    """allowed | denied | pending, via Agent 5 (audited). Anything else fails closed."""
    out = agent5.run(
        AgentInput(
            request_id=request_id, user_id=user_id, task="check_and_execute", state=state,
            context={"action": "external_escalation",
                     "payload": {"risk_level": risk.get("level"), "rule_ids": list(risk.get("reasons") or [])}},
            requested_by="orchestrator"),
        state)
    if out.status == "error":
        raise HandoffError("governance_failed", "The consent check could not be completed; nothing was sent.", 502)
    for item in out.evidence:
        if isinstance(item, dict) and item.get("kind") == "consent_check":
            return str(item.get("result"))
    raise HandoffError("governance_failed", "The consent check returned no decision; nothing was sent.", 502)


def _audit(user_id: str, state, request_id: str, action: str, decision: str, level: str) -> bool:
    """Best-effort audit record through Agent 5 (standard event, paths only)."""
    event = {
        "timestamp": _now().astimezone().isoformat(timespec="seconds"), "request_id": request_id,
        "agent": "orchestrator", "action": action, "data_accessed": ["risk_status.level"],
        "tool_used": "clinician_gateway", "source": ["handoff_service"], "decision": decision[:180],
        "risk_level": level, "human_required": True}
    try:
        out = agent5.run(
            AgentInput(request_id=request_id, user_id=user_id, task="record_audit", state=state,
                       context={"audit_events": [event]}, requested_by="orchestrator"), state)
        return out.status != "error"
    except Exception:  # noqa: BLE001
        logger.exception("Audit of %s failed", action)
        return False


# ---- views -------------------------------------------------------------------------------------------------
def _reply_view(row: dict) -> Optional[dict]:
    if row["status"] != "replied":
        return None
    return {"note": row["reply_note"], "reviewer_id": row["reviewer_id"],
            "replied_at": row["replied_at"].isoformat(), "label": REPLY_LABEL}


def patient_view(row: dict) -> dict:
    return {
        "handoff_id": str(row["handoff_id"]), "status": row["status"],
        "sent_at": row["sent_at"].isoformat(), "risk_level": row["risk_level"],
        "trigger": row["trigger_source"],  # "auto" (standing consent + HIGH risk) or "patient" (tap)
        "shared": shared_items(row["bundle"]),
        "delivery": {"delivered_to_real_clinician": False, "simulated_by_mock": True,
                     "receipt_id": row["gateway_receipt"]},
        "reply": _reply_view(row),
    }


def clinician_item(row: dict) -> dict:
    return {
        "handoff_id": str(row["handoff_id"]), "patient": row["patient_pseudonym"],
        "risk_level": row["risk_level"], "gestational_week": row["gestational_week"],
        "rule_ids": list(row["rule_ids"] or []), "sent_at": row["sent_at"].isoformat(),
        "status": row["status"], "trigger": row["trigger_source"],
    }


def clinician_detail(row: dict) -> dict:
    return {**clinician_item(row), "summary": summarize_bundle(row["bundle"]), "reply": _reply_view(row),
            "fhir_path": f"/clinician/handoffs/{row['handoff_id']}/fhir",
            "note": "Values are patient-confirmed, not clinician-verified. A rule-based rating, not a diagnosis."}


# ---- patient side ------------------------------------------------------------------------------------------
def create_handoff(user_id: str, *, trigger: str = "patient", consent: Optional[str] = None) -> dict:
    """Share a summary of the user's current assessment with a clinician (idempotent).

    trigger: "patient" (the user asked, at MODERATE or HIGH risk). Nothing is ever sent automatically; "auto" is kept only so older
             rows and tests still make sense, and it can only be used for a HIGH assessment.
    consent: a consent result already obtained from Agent 5 for THIS request (allowed|denied|pending);
             None means check it here. Either way, nothing is sent unless it is "allowed".
    """
    request_id = f"req_{uuid.uuid4().hex[:12]}"
    try:
        state = get_shared_state(user_id, strict=True)
    except UserNotFoundError:
        raise HandoffError("user_not_found", "User not found.", 404)
    except StateLoadError:
        raise HandoffError("state_unavailable", "Your records could not be read; nothing was sent.", 503)

    risk = RiskRepository().get_current(user_id)
    if risk is None:
        raise HandoffError("no_assessment", "There is no risk assessment to share yet.", 409)
    # automatic sharing is only for HIGH; when the patient asks herself, MODERATE is enough (she is choosing to involve a doctor)
    allowed_levels = ("HIGH", "MODERATE") if trigger == "patient" else ("HIGH",)
    if risk["level"] not in allowed_levels:
        if trigger == "patient":
            raise HandoffError("risk_not_elevated", "A summary can be shared when your current risk is Moderate or High.", 409)
        raise HandoffError("not_high_risk", "A summary can be shared automatically when the current risk is HIGH.", 409)

    repo = HandoffRepository()
    existing = repo.get_for_assessment(str(risk["risk_status_id"]))
    if existing is not None and existing["gateway_receipt"]:
        return {**patient_view(existing), "already_sent": True, "audit_recorded": True}
    if trigger == "patient" and existing is None:
        latest = repo.list_for_user(user_id, 1)
        if latest and latest[0]["status"] == "pending" and latest[0]["gateway_receipt"]:
            # one summary at a time: a doctor is still looking at the previous one
            return {**patient_view(latest[0]), "already_sent": True, "audit_recorded": True}

    consent = consent if consent is not None else _consent(user_id, state, request_id, risk)
    if consent != "allowed":
        raise HandoffError("consent_" + consent, "You have not allowed sharing with a clinician, so nothing was sent.", 403)

    if existing is None:
        handoff_id = str(uuid.uuid4())
        bundle = build_bundle(state, risk, handoff_id=handoff_id, salt=settings.pseudonym_salt, now=_now(),
                              trigger=trigger)
        summary = summarize_bundle(bundle)
        existing, created = repo.create(
            handoff_id=handoff_id, user_id=user_id, risk_status_id=str(risk["risk_status_id"]),
            request_id=request_id, pseudonym=pseudonym(user_id, settings.pseudonym_salt),
            risk_level=risk["level"], week=summary["gestational_week"],
            rule_ids=summary["rule_ids"], bundle=bundle, trigger=trigger)
    else:
        created = False

    try:
        receipt = get_gateway().send_bundle(existing["bundle"])
    except (GatewayError, Exception) as exc:  # noqa: BLE001 — stored as pending, can be retried
        logger.warning("Hand-off %s not delivered: %s", existing["handoff_id"], exc)
        raise HandoffError("gateway_failed", "The summary was saved but could not be delivered. Please try again.", 502)
    repo.set_receipt(str(existing["handoff_id"]), receipt["receipt_id"])
    row = repo.get(str(existing["handoff_id"]))
    audited = _audit(user_id, state, request_id, "clinician_handoff_created",
                     f"handoff_id={row['handoff_id']}; level={row['risk_level']}; trigger={row['trigger_source']}; gateway=mock", row["risk_level"])
    return {**patient_view(row), "already_sent": not created, "audit_recorded": audited}



def list_for_patient(user_id: str) -> list[dict]:
    return [patient_view(r) for r in HandoffRepository().list_for_user(user_id)]


# ---- clinician side ----------------------------------------------------------------------------------------
def queue(status: Optional[str], limit: int = 50) -> list[dict]:
    if status not in (None, "pending", "replied"):
        raise HandoffError("bad_status", "status must be pending or replied.", 422)
    return [clinician_item(r) for r in HandoffRepository().list_queue(status, limit)]


def detail(handoff_id: str) -> dict:
    row = HandoffRepository().get(_uuid(handoff_id))
    if row is None:
        raise HandoffError("not_found", "Hand-off not found.", 404)
    return clinician_detail(row)


def fhir(handoff_id: str) -> dict:
    row = HandoffRepository().get(_uuid(handoff_id))
    if row is None:
        raise HandoffError("not_found", "Hand-off not found.", 404)
    return row["bundle"]


def reply(handoff_id: str, reviewer_id: str, note: str) -> dict:
    note, reviewer_id = (note or "").strip(), (reviewer_id or "").strip()
    if not note or not reviewer_id:
        raise HandoffError("empty_reply", "A reviewer id and a short note are required.", 422)
    if len(note) > MAX_NOTE:
        raise HandoffError("reply_too_long", f"Keep the reply under {MAX_NOTE} characters.", 422)
    repo = HandoffRepository()
    try:
        row = repo.reply(_uuid(handoff_id), reviewer_id, note)
    except HandoffNotFound:
        raise HandoffError("not_found", "Hand-off not found.", 404)
    except HandoffAlreadyReplied:
        raise HandoffError("already_replied", "This hand-off already has a reply.", 409)
    try:
        state = get_shared_state(str(row["user_id"]))
        _audit(str(row["user_id"]), state, f"req_{uuid.uuid4().hex[:12]}", "clinician_reply_recorded",
               f"handoff_id={row['handoff_id']}; reviewer recorded", row["risk_level"])
    except Exception:  # noqa: BLE001
        logger.exception("Audit of the clinician reply failed")
    return {**clinician_detail(row),
            "reply_fhir": reply_communication(str(row["handoff_id"]), row["bundle"], note, reviewer_id, row["replied_at"])}


def _uuid(value: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        raise HandoffError("bad_id", "Invalid hand-off id.", 422)
