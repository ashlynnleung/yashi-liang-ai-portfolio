"""My records (patient side, no login yet, like the other patient endpoints): list, correct, withdraw, restore."""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from api.session import require_path_user
from services import records_service as svc

router = APIRouter(tags=["my records (patient)"], dependencies=[Depends(require_path_user)])


def _uuid(*ids: str) -> None:
    for value in ids:
        try:
            UUID(value)
        except ValueError:
            raise HTTPException(400, "ids must be UUIDs")


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except svc.RecordsError as exc:
        raise HTTPException(exc.status, {"code": exc.code, "message": exc.message}) from exc


class ReportEdit(BaseModel):
    values: dict[str, float] = Field(description="the complete corrected set of numbers (indicator key -> number)")
    title: Optional[str] = Field(default=None, max_length=svc.MAX_TITLE)
    report_date: Optional[str] = Field(default=None, description="YYYY-MM-DD, not in the future")


class SymptomEdit(BaseModel):
    severity: str


@router.get("/users/{user_id}/records")
def my_records(user_id: str):
    """Everything the patient saved (reports and symptoms), newest first, including what she withdrew."""
    _uuid(user_id)
    return _call(svc.list_records, user_id)


@router.put("/users/{user_id}/records/reports/{report_id}")
def correct_report(user_id: str, report_id: str, body: ReportEdit):
    """Replace the numbers of one saved report (and optionally its title or date). Audited first, then the risk is checked again."""
    _uuid(user_id, report_id)
    return _call(svc.update_report, user_id, report_id, body.values, title=body.title, report_date=body.report_date)


@router.put("/users/{user_id}/records/symptoms/{symptom_id}")
def correct_symptom(user_id: str, symptom_id: str, body: SymptomEdit):
    _uuid(user_id, symptom_id)
    return _call(svc.update_symptom, user_id, symptom_id, body.severity)


@router.post("/users/{user_id}/records/{kind}/{record_id}/withdraw")
def withdraw(user_id: str, kind: str, record_id: str):
    """Stop using a record (kind: report|symptom). It is kept and can be restored; a summary already shared cannot be recalled."""
    _uuid(user_id, record_id)
    return _call(svc.set_withdrawn, user_id, kind, record_id, True)


@router.post("/users/{user_id}/records/{kind}/{record_id}/restore")
def restore(user_id: str, kind: str, record_id: str):
    _uuid(user_id, record_id)
    return _call(svc.set_withdrawn, user_id, kind, record_id, False)
