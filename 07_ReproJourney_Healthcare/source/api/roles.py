"""Role gate for the clinician and auditor APIs (demo-grade separation, NOT real authentication).

`Authorization: Bearer <token>`; tokens come from CLINICIAN_TOKEN / AUDITOR_TOKEN. A role whose token is not
configured is refused (503, fail closed). The patient endpoints keep their existing behaviour (no login yet).
Tokens are compared in constant time and never logged.
"""
from __future__ import annotations

import hmac
from typing import Callable, Optional

from fastapi import Header, HTTPException

from config import settings

ROLES = {"clinician": "clinician_token", "auditor": "auditor_token"}


def require_role(role: str) -> Callable[..., str]:
    attr = ROLES[role]

    def dependency(authorization: Optional[str] = Header(default=None)) -> str:
        expected = getattr(settings, attr, None)
        if not expected:
            raise HTTPException(503, f"{role} access is not configured on this server")
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "Missing bearer token", headers={"WWW-Authenticate": "Bearer"})
        if not hmac.compare_digest(authorization[7:].encode(), expected.encode()):
            raise HTTPException(403, f"Not allowed for the {role} role")
        return role

    return dependency
