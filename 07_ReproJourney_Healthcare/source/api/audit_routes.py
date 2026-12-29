"""Read-only audit endpoints for the auditor role (bearer token). Decisions and data-access paths only."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from api.roles import require_role
from services import audit_view as view

router = APIRouter(prefix="/audit", tags=["audit (auditor)"],
                   dependencies=[Depends(require_role("auditor"))])

_FILTERS = ("request_id", "agent", "risk_level", "action", "since", "until")


def _wrap(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except view.AuditViewError as exc:
        raise HTTPException(exc.status, {"code": exc.code, "message": exc.message}) from exc


@router.get("/events")
def events(request_id: Optional[str] = None, agent: Optional[str] = None, risk_level: Optional[str] = None,
           action: Optional[str] = None, since: Optional[str] = None, until: Optional[str] = None,
           human_required: Optional[bool] = None, limit: int = Query(default=100, ge=1, le=view.MAX_LIMIT)):
    return _wrap(view.events, request_id=request_id, agent=agent, risk_level=risk_level, action=action,
                 since=since, until=until, human_required=human_required, limit=limit)


@router.get("/stats")
def stats(request_id: Optional[str] = None, agent: Optional[str] = None, risk_level: Optional[str] = None,
          action: Optional[str] = None, since: Optional[str] = None, until: Optional[str] = None):
    return _wrap(view.stats, request_id=request_id, agent=agent, risk_level=risk_level, action=action,
                 since=since, until=until)


@router.get("/integrity")
def integrity():
    return _wrap(view.integrity)


@router.get("/consents")
def consents():
    return _wrap(view.consents)


@router.get("/requests/{request_id}")
def request_trace(request_id: str):
    return _wrap(view.request_trace, request_id)
