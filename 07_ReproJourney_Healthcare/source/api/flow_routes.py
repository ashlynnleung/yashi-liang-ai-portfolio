"""The step-by-step care flow (patient side): explain what she saved, check her risk when she agrees, tell her when a check is due.

record saved -> /interpret (a calm explanation) -> she agrees -> /risk/assess -> she agrees -> POST /users/{id}/handoff (handoff_routes).
Nothing here sends anything to a doctor, and nothing runs the risk rules unless she asked for it.
"""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from agents import orchestrator
from api.session import require_path_user
from repositories.records_repo import RecordsRepository
from repositories.risk_repo import RiskRepository
from services import records_service

router = APIRouter(tags=["care flow (patient)"], dependencies=[Depends(require_path_user)])
MAX_IDS = 25


def _uuid(*ids: str) -> None:
    for value in ids:
        try:
            UUID(value)
        except ValueError:
            raise HTTPException(400, "ids must be UUIDs")


class InterpretBody(BaseModel):
    report_ids: list[str] = Field(default_factory=list, max_length=MAX_IDS)
    symptom_ids: list[str] = Field(default_factory=list, max_length=MAX_IDS)


@router.post("/users/{user_id}/interpret")
def interpret(user_id: str, body: InterpretBody):
    """A plain-language explanation of the records she just saved (Agent 3, guideline evidence, no verdict on the values)."""
    _uuid(user_id, *body.report_ids, *body.symptom_ids)
    out = orchestrator.run(user_id, "interpret", context={"report_ids": body.report_ids, "symptom_ids": body.symptom_ids}, requested_by="user")
    return out.model_dump()


@router.post("/users/{user_id}/risk/assess")
def assess_risk(user_id: str):
    """Run the rule-based risk check now, because she agreed. Audited like every assessment; sends nothing."""
    _uuid(user_id)
    return {"risk": records_service.reassess(user_id, "user_requested")}


@router.get("/users/{user_id}/risk/status")
def risk_status(user_id: str):
    """Is her risk level up to date? `check_due` is true when a record changed after the last assessment (or none was ever made)."""
    _uuid(user_id)
    current = RiskRepository().get_current(user_id)
    changed_at = RecordsRepository().latest_change_at(user_id)
    assessed_at = current["assessed_at"] if current else None
    due = bool(changed_at and (assessed_at is None or changed_at > assessed_at))
    return {"level": current["level"] if current else None, "assessed_at": assessed_at.isoformat() if assessed_at else None,
            "records_changed_at": changed_at.isoformat() if changed_at else None, "check_due": due}
