"""Doctor hand-off endpoints: patient side (no login yet) and clinician side (bearer token)."""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from api.session import require_path_user
from pydantic import BaseModel, Field

from api.roles import require_role
from services import consent_service, handoff_service as svc

patient = APIRouter(tags=["handoff (patient)"], dependencies=[Depends(require_path_user)])
clinician = APIRouter(prefix="/clinician", tags=["handoff (clinician)"],
                      dependencies=[Depends(require_role("clinician"))])


def _raise(exc: svc.HandoffError):
    raise HTTPException(exc.status, {"code": exc.code, "message": exc.message}) from exc


def _check_user(user_id: str) -> None:
    try:
        UUID(user_id)
    except ValueError:
        raise HTTPException(400, "user_id must be a UUID")


# ---- patient -----------------------------------------------------------------------------------------------
@patient.post("/users/{user_id}/handoff")
def share_with_clinician(user_id: str):
    """Ask for a short summary of the current assessment to be shared with a clinician (FHIR R4 Bundle).

    Allowed at MODERATE or HIGH. 403 consent_denied / consent_pending, 409 no_assessment / risk_not_elevated, 502 gateway_failed.
    Repeating the call returns the existing hand-off (`already_sent: true`)."""
    _check_user(user_id)
    try:
        return svc.create_handoff(user_id)
    except svc.HandoffError as exc:
        _raise(exc)


class ConsentBody(BaseModel):
    allow_external_escalation: bool


@patient.put("/users/{user_id}/consent")
def set_consent(user_id: str, body: ConsentBody):
    """The patient's own choice: may a short summary be shared with a doctor when the risk needs it?

    Audited first (`consent_update`, no identifiers). 404 unknown user, 503 if the audit record cannot be written."""
    _check_user(user_id)
    try:
        return consent_service.set_external_sharing(user_id, body.allow_external_escalation)
    except consent_service.ConsentError as exc:
        raise HTTPException(exc.status, {"code": exc.code, "message": exc.message}) from exc


@patient.get("/users/{user_id}/handoffs")
def my_handoffs(user_id: str):
    """What I shared, its status and the clinician's short reply (if any)."""
    _check_user(user_id)
    try:
        return {"handoffs": svc.list_for_patient(user_id)}
    except svc.HandoffError as exc:
        _raise(exc)


# ---- clinician ---------------------------------------------------------------------------------------------
class ReplyBody(BaseModel):
    reviewer_id: str = Field(min_length=1, max_length=255)
    note: str = Field(min_length=1, max_length=svc.MAX_NOTE)


@clinician.get("/handoffs")
def queue(status: Optional[str] = Query(default=None), limit: int = Query(default=50, ge=1, le=200)):
    try:
        return {"handoffs": svc.queue(status, limit)}
    except svc.HandoffError as exc:
        _raise(exc)


@clinician.get("/handoffs/{handoff_id}")
def case(handoff_id: str):
    try:
        return svc.detail(handoff_id)
    except svc.HandoffError as exc:
        _raise(exc)


@clinician.get("/handoffs/{handoff_id}/fhir")
def case_fhir(handoff_id: str):
    try:
        return svc.fhir(handoff_id)
    except svc.HandoffError as exc:
        _raise(exc)


@clinician.post("/handoffs/{handoff_id}/reply")
def reply(handoff_id: str, body: ReplyBody):
    """One short reply per hand-off. 409 if it already has one."""
    try:
        return svc.reply(handoff_id, body.reviewer_id, body.note)
    except svc.HandoffError as exc:
        _raise(exc)
