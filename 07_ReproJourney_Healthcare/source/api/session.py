"""Who is asking? The patient's session cookie, and the one rule: a patient only reaches her own data.

`authorize(request, user_id)` is called by every patient endpoint. With PATIENT_AUTH on (the default) a request without a valid session
gets 401 and a request for someone else's id gets 403. The tests switch PATIENT_AUTH off (tests/conftest.py) and test this module on its own.
"""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request, Response

from config import settings
from services import auth_service

COOKIE = "rj_session"


def current_user(request: Request) -> Optional[str]:
    return auth_service.read_session(request.cookies.get(COOKIE))


def set_session(response: Response, user_id: str) -> None:
    response.set_cookie(COOKIE, auth_service.issue_session(user_id), max_age=auth_service.SESSION_SECONDS, httponly=True, samesite="lax", path="/")


def clear_session(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/")


def authorize(request: Request, user_id: Optional[str]) -> None:
    if not settings.patient_auth:
        return
    me = current_user(request)
    if me is None:
        raise HTTPException(401, {"code": "not_signed_in", "message": "Please log in first."})
    if user_id is None or str(user_id) != me:
        raise HTTPException(403, {"code": "not_your_data", "message": "That belongs to another profile."})


def require_path_user(request: Request) -> None:
    """Router-level guard for routes that carry /users/{user_id}/... in the path."""
    authorize(request, request.path_params.get("user_id"))
