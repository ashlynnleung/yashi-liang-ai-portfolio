"""The patient's own answer to "may I share a short summary with a doctor if my risk needs it?".

Changing it is audited first (no audit record, no change), exactly like other governance actions, and only touches the
external-sharing flag and the "asked" timestamp. Agent 5's consent gate reads the stored values on every share.
"""
from __future__ import annotations

from repositories.user_repo import UserRepository
from services import audit_view


class ConsentError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def set_external_sharing(user_id: str, allow: bool) -> dict:
    repo = UserRepository()
    if repo.get_consent(user_id) is None:
        raise ConsentError("user_not_found", "User not found.", 404)
    try:
        audit_view.record_event("consent_update", f"external_escalation={'allowed' if allow else 'denied'}; source=patient_app")
    except audit_view.AuditViewError as exc:
        raise ConsentError("audit_unavailable", "Your choice could not be recorded, so nothing was changed.", 503) from exc
    repo.update_consent(user_id, allow_external_escalation=bool(allow))
    row = repo.get_consent(user_id) or {}
    return {"allow_external_escalation": bool(row.get("allow_external_escalation")),
            "consent_given_at": row["consent_given_at"].isoformat() if row.get("consent_given_at") else None}
