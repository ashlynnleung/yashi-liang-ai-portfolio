"""Opt-in DEMO MODE (DEMO_AUTOLOGIN=1): one-click role switching without typing tokens.

This is a convenience for recording a demo on ONE computer, not authentication:
* off by default; when off every endpoint here answers 404 (status says enabled=false);
* only requests that come from this computer (loopback) are served, and cross-site browser requests are refused;
* tokens are handed out only if they are configured, and each hand-out is written to the audit log
  (`demo_login`), so an auditor can see that demo mode was used;
* it can create fresh demo patients (insert-only), never delete or change anything.
Turn it off after the demo.
"""
from __future__ import annotations

from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from api import session
from config import settings
from services import audit_view
from services.demo_user import create_demo_user

router = APIRouter(prefix="/demo", tags=["demo mode"])
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _is_local(request: Request) -> bool:
    return bool(request.client) and request.client.host in LOOPBACK


def _guard(request: Request) -> None:
    if not settings.demo_autologin:
        raise HTTPException(404, "Demo mode is off")
    if not _is_local(request):
        raise HTTPException(403, "Demo mode only works from this computer")
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Cross-site requests are not allowed in demo mode")


@router.get("/status")
def status(request: Request):
    """The front ends ask this first. Never an error: disabled just means enabled=false."""
    return {"enabled": bool(settings.demo_autologin and _is_local(request))}


class LoginBody(BaseModel):
    role: Literal["clinician", "auditor"]


@router.post("/login")
def login(body: LoginBody, request: Request):
    """Hand the role's configured token to the page (which then uses it like a typed one)."""
    _guard(request)
    site = getattr(request.state, "site", body.role)
    if settings.role_split and site != body.role:         # the clinician page can only fetch the clinician preset, and so on
        raise HTTPException(404, "Not found")
    token = settings.clinician_token if body.role == "clinician" else settings.auditor_token
    if not token:
        raise HTTPException(503, f"{body.role} access is not configured on this server (no token in .env)")
    try:
        audit_view.record_event("demo_login", f"role={body.role}; via=demo_mode")
    except audit_view.AuditViewError as exc:
        raise HTTPException(exc.status, exc.message) from exc  # audit first: no record, no hand-out
    return {"role": body.role, "token": token,
            "note": "Demo mode is on: anyone on this computer can open this role. Turn it off after the demo."}


class NewUserBody(BaseModel):
    consent: bool = True
    name: str = Field(default="Demo Mum", max_length=60)
    week: int = Field(default=26, ge=4, le=40)


@router.post("/new-user")
def new_user(body: NewUserBody, request: Request, response: Response):
    """A fresh demo patient (consent for doctor hand-off ON or OFF). Insert-only."""
    _guard(request)
    uid = create_demo_user(body.name, body.week, body.consent)
    session.set_session(response, uid)          # the quick-access patient is signed in on this browser
    return {"user_id": uid, "consent_to_share": body.consent, "app_url": f"/app/?user={uid}"}
