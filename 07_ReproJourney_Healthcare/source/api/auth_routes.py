"""Patient entrance: create a profile, log in, log out, who am I, and (quick access only) a sample profile."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from api import session
from api.demo_routes import _guard as demo_guard
from config import settings
from services import auth_service, sample_profiles

router = APIRouter(prefix="/auth", tags=["patient login"])


def _fail(exc: auth_service.AuthError):
    raise HTTPException(exc.status, {"code": exc.code, "message": exc.message}) from exc


class Allergy(BaseModel):
    allergen: str = Field(max_length=100)
    allergen_type: str = "other"
    reaction_type: Optional[str] = Field(default=None, max_length=50)
    reaction_severity: str = "unknown"


class RegisterBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)
    display_name: str = Field(max_length=100)
    age: float
    height_cm: Optional[float] = None
    weight_kg: Optional[float] = None
    gestational_week: Optional[float] = None
    due_date: Optional[str] = Field(default=None, max_length=10)
    gravida: Optional[float] = None
    para: Optional[float] = None
    allergies: list[Allergy] = Field(default_factory=list, max_length=5)
    allow_external_escalation: bool = False


class LoginBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class SampleBody(BaseModel):
    sharing: bool = True


@router.post("/register")
def register(body: RegisterBody, response: Response):
    """Create a profile (user, pregnancy, allergies, her sharing choice) and sign her in."""
    try:
        uid = auth_service.register(body.model_dump())
    except auth_service.AuthError as exc:
        _fail(exc)
    session.set_session(response, uid)
    return {"user_id": uid, "display_name": auth_service.display_name(uid)}


@router.post("/login")
def login(body: LoginBody, response: Response):
    try:
        uid = auth_service.login(body.email, body.password)
    except auth_service.AuthError as exc:
        _fail(exc)
    session.set_session(response, uid)
    return {"user_id": uid, "display_name": auth_service.display_name(uid)}


@router.post("/logout")
def logout(response: Response):
    session.clear_session(response)
    return {"signed_out": True}


@router.get("/me")
def me(request: Request):
    uid = session.current_user(request)
    name = auth_service.display_name(uid) if uid else None
    if not uid or name is None:
        raise HTTPException(401, {"code": "not_signed_in", "message": "Please log in first."})
    return {"user_id": uid, "display_name": name}


@router.get("/options")
def options(request: Request):
    """What the entrance page may offer. Samples exist only while quick access is on and only for this computer."""
    from api.demo_routes import _is_local
    return {"samples": bool(settings.demo_autologin and _is_local(request))}


@router.post("/sample")
def sample(body: SampleBody, request: Request, response: Response):
    """A random complete sample patient (quick access only, this computer only). Signed in straight away; no password."""
    demo_guard(request)
    made = sample_profiles.create_sample(sharing=body.sharing)
    session.set_session(response, made["user_id"])
    return made
