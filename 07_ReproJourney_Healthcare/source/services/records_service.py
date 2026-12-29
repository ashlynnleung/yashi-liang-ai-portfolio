"""The patient's own records: list, correct, withdraw and restore what she saved ("My records").

Rules kept from the rest of the project:
* the patient decides: nothing here runs unless she asked (the page shows her what changes before she confirms);
* audit first: no audit record, no change; the audit text carries no health values;
* nothing is hard-deleted: a withdrawn record is kept (audit trail, restore) but every state read ignores it, so the risk check,
  the chart, the answers and any new summary stop using it;
* after a change the risk level may be out of date: the response says `risk_check_suggested` and the app ASKS her; the check only runs
  (`reassess`) when she agrees. Nothing is ever sent to a doctor from here;
* a summary that was already shared is a frozen snapshot: it cannot be recalled, and the response says so.
"""
from __future__ import annotations

import logging
import math
import re
import uuid
from datetime import date, datetime
from typing import Any, Optional

from repositories.handoff_repo import HandoffRepository
from repositories.records_repo import RecordsRepository
from repositories.state_loader import get_shared_state
from services import audit_view

logger = logging.getLogger(__name__)

SEVERITIES = ("mild", "moderate", "severe", "unknown")
MAX_TITLE = 120
MIN_DATE = date(2000, 1, 1)

_TYPE_NAME = {
    "blood_test": "Blood test", "gtt": "Glucose test", "ultrasound": "Ultrasound scan", "nipt": "NIPT screening",
    "urine_test": "Urine test", "nt_scan": "NT scan", "other": "Health report", "lab_other": "Lab report",
}
# Indicators a patient may correct or add: every numeric key the reader (OCR/typed) can produce.
_NON_NUMERIC = {"report_date", "hospital_name", "trisomy_21_risk", "trisomy_18_risk", "trisomy_13_risk"}
# plausible ranges: a typo is refused instead of being saved (and then graded as a real reading)
_RANGES = {
    "systolic_bp": (50, 300), "diastolic_bp": (30, 200), "fasting_glucose": (1, 30), "fasting_glucose_mg_dl": (20, 500),
    "hemoglobin_g_dl": (3, 20), "hematocrit_pct": (5, 70), "platelet_count_k_ul": (5, 1500), "wbc_k_ul": (0.1, 200),
    "rbc_million_ul": (0.5, 10), "mcv_fl": (40, 160), "mch_pg": (10, 60), "mchc_g_dl": (20, 45), "rdw_cv_pct": (5, 40),
    "mpv_fl": (3, 20), "pdw_pct": (5, 30), "plateletcrit_pct": (0, 5), "fetal_heart_rate": (50, 300),
    "maternal_weight_kg": (20, 250), "fundal_height_cm": (5, 60), "gestational_week": (1, 45), "gestational_day": (0, 6),
}


class RecordsError(Exception):
    def __init__(self, code: str, message: str, status: int):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


def editable_keys() -> set[str]:
    """Numeric indicator keys a patient may set (same names the reader uses)."""
    from tools.ocr_extraction_tool import RULES  # heavy import, only when needed
    keys = {k for k in RULES if k not in _NON_NUMERIC}
    return keys | {"fasting_glucose", "fasting_glucose_mg_dl", "platelet_count_k_ul", "systolic_bp", "diastolic_bp"}


# ---- views --------------------------------------------------------------------------------------------------
def _iso(value: Any) -> Optional[str]:
    return value.isoformat() if isinstance(value, (date, datetime)) else (str(value) if value else None)


def _source(row: dict) -> str:
    if row.get("ocr_engine") == "typed_by_user":
        return "typed"
    fmt = (row.get("file_format") or "").lower()
    if fmt == "pdf":
        return "pdf"
    if fmt in ("jpg", "jpeg", "png", "tif", "tiff", "bmp", "webp"):
        return "photo"
    return "file" if row.get("source_file") else "other"


def _source_name(row: dict) -> Optional[str]:
    path = row.get("source_file")
    if not path:
        return None
    name = re.split(r"[\\/]", str(path))[-1]
    return re.sub(r"^[0-9a-f]{32}_", "", name) or None      # the upload folder prefixes a random id


def report_view(row: dict) -> dict:
    data = row.get("extracted_data") or {}
    values = {k: v for k, v in data.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    source = _source(row)
    name = row.get("report_title") or ("Numbers I typed" if source == "typed" else f"{_TYPE_NAME.get(row.get('report_type'), 'Health report')}")
    return {
        "id": str(row["report_id"]), "kind": "report", "name": name, "type": row.get("report_type"),
        "date": _iso(row.get("report_date")), "source": source, "source_name": _source_name(row),
        "status": row.get("user_confirmation_status"), "values": values, "value_count": len(values),
        "reading_confidence": float(row["ocr_confidence"]) if row.get("ocr_confidence") is not None else None,
        "reviewed_by_doctor": bool(row.get("verified_by_clinician")),
        "saved_at": _iso(row.get("created_at")), "withdrawn_at": _iso(row.get("withdrawn_at")),
    }


def symptom_view(row: dict) -> dict:
    return {
        "id": str(row["symptom_id"]), "kind": "symptom", "name": str(row["symptom"]).replace("_", " ").capitalize(),
        "date": _iso(row.get("timestamp")), "severity": row.get("severity"), "description": row.get("user_description"),
        "source": "chat" if row.get("data_source") == "chatbox" else "typed", "status": row.get("user_confirmation_status"),
        "saved_at": _iso(row.get("created_at")), "withdrawn_at": _iso(row.get("withdrawn_at")),
    }


def list_records(user_id: str) -> dict:
    repo = RecordsRepository()
    reports = [report_view(r) for r in repo.list_reports(user_id)]
    symptoms = [symptom_view(s) for s in repo.list_symptoms(user_id)]
    return {"reports": reports, "symptoms": symptoms,
            "counts": {"reports": len(reports), "symptoms": len(symptoms),
                       "withdrawn": sum(1 for r in [*reports, *symptoms] if r["withdrawn_at"])}}


# ---- validation ---------------------------------------------------------------------------------------------
def _clean_values(new: dict, current: dict, allowed: set[str]) -> dict:
    """The corrected numbers. Unknown names, non-numbers and implausible values are refused with a clear message."""
    if not isinstance(new, dict) or not new:
        raise RecordsError("no_values", "A report needs at least one value. To remove the whole report, withdraw it instead.", 422)
    clean: dict[str, float] = {}
    for key, raw in new.items():
        if key not in allowed and key not in current:
            raise RecordsError("unknown_indicator", f"“{key}” is not a value I can record.", 422)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            raise RecordsError("bad_value", f"{key}: please enter a number.", 422)
        low, high = _RANGES.get(key, (0, 100) if key.endswith("_pct") else (0, 100000))
        if not low <= raw <= high:
            raise RecordsError("implausible_value", f"{key}: {raw} is outside {low} to {high}; please check it.", 422)
        clean[key] = raw
    return clean


def _parse_date(value: Optional[str], current: date) -> date:
    if not value:
        return current
    try:
        d = date.fromisoformat(str(value)[:10])
    except ValueError:
        raise RecordsError("bad_date", "The date must look like 2026-10-02.", 422)
    if d > date.today() or d < MIN_DATE:
        raise RecordsError("bad_date", "The date cannot be in the future.", 422)
    return d


def _int_or_none(v: Any) -> Optional[int]:
    return int(round(v)) if isinstance(v, (int, float)) else None


# ---- audit + risk -------------------------------------------------------------------------------------------
def _audit(action: str, kind: str, record_id: str, detail: str = "") -> None:
    text = f"{kind}; id={record_id[:8]}; source=patient_app" + (f"; {detail}" if detail else "")
    try:
        audit_view.record_event(action, text)
    except audit_view.AuditViewError as exc:
        raise RecordsError("audit_unavailable", "This change could not be recorded, so nothing was changed.", 503) from exc


def reassess(user_id: str, trigger: str) -> dict:
    """Run the risk check again on what is left. Never raises: a failure is reported, and is never shown as low risk."""
    from agents.orchestrator import _run_risk_with_governance   # late import: the orchestrator imports services
    from schemas.agent_io import AgentInput
    request_id = f"req_{uuid.uuid4().hex[:12]}"
    try:
        state = get_shared_state(user_id, strict=True)
        out = _run_risk_with_governance(
            AgentInput(request_id=request_id, user_id=user_id, task="assess_risk", state=state,
                       context={"trigger": trigger}, requested_by="orchestrator"), state, escalate=False)
        if out.status == "error":
            raise RuntimeError(out.error or "risk_assessment_failed")
    except Exception as exc:  # noqa: BLE001
        logger.exception("Risk check after a records change failed")
        return {"performed": True, "completed": False, "risk_level": "UNKNOWN", "error": type(exc).__name__,
                "note": "Your change was saved, but the risk check could not finish. This is not a low-risk result."}
    return {"performed": True, "completed": True, "risk_level": out.risk_level, "requires_human": out.requires_human,
            "summary": out.summary, "next_action": list(out.next_action), "evidence": out.evidence,
            "request_id": request_id}


def _after(user_id: str, record: dict, trigger: str, *, changed: bool = True) -> dict:
    return {"record": record, "changed": changed, "risk_check_suggested": changed,
            "earlier_summary_shared": bool(HandoffRepository().list_for_user(user_id, 1))}


# ---- changes ------------------------------------------------------------------------------------------------
def update_report(user_id: str, report_id: str, values: dict, *, title: Optional[str] = None,
                  report_date: Optional[str] = None) -> dict:
    repo = RecordsRepository()
    row = repo.get_report(user_id, report_id)
    if row is None:
        raise RecordsError("record_not_found", "I could not find that report.", 404)
    if row.get("withdrawn_at"):
        raise RecordsError("record_withdrawn", "This report is withdrawn. Restore it first if you want to change it.", 409)
    data = dict(row.get("extracted_data") or {})
    current = {k: v for k, v in data.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    clean = _clean_values(values, current, editable_keys())
    when = _parse_date(report_date, row["report_date"])
    new_title = (title if title is not None else row.get("report_title"))
    new_title = (str(new_title).strip()[:MAX_TITLE] or None) if new_title is not None else None

    changed_values = sum(1 for k in set(clean) | set(current) if clean.get(k) != current.get(k))
    date_changed = when != row["report_date"]
    title_changed = new_title != (row.get("report_title") or None)
    if not (changed_values or date_changed or title_changed):
        return _after(user_id, report_view(row), "records_update", changed=False)

    _audit("record_update", "report", report_id,
           f"values_changed={changed_values}; date_changed={str(date_changed).lower()}; title_changed={str(title_changed).lower()}")
    kept = {k: v for k, v in data.items() if k not in current}            # text fields (hospital name, ...) stay as they were
    merged = {**kept, **clean}
    updated = repo.update_report(
        user_id, report_id, extracted_data=merged, title=new_title, report_date=when.isoformat(), reset_week=date_changed,
        fetal_heart_rate=_int_or_none(clean.get("fetal_heart_rate")), fetal_count=_int_or_none(clean.get("fetal_count")),
        estimated_fetal_weight_g=_int_or_none(clean.get("estimated_fetal_weight_g")))
    if updated is None:                       # lost a race with a withdrawal
        raise RecordsError("record_withdrawn", "This report changed in the meantime. Please reopen it.", 409)
    return _after(user_id, report_view(updated), "records_update")


def update_symptom(user_id: str, symptom_id: str, severity: str) -> dict:
    if severity not in SEVERITIES:
        raise RecordsError("bad_severity", "Severity must be mild, moderate, severe or unknown.", 422)
    repo = RecordsRepository()
    row = repo.get_symptom(user_id, symptom_id)
    if row is None:
        raise RecordsError("record_not_found", "I could not find that symptom.", 404)
    if row.get("withdrawn_at"):
        raise RecordsError("record_withdrawn", "This symptom is withdrawn. Restore it first if you want to change it.", 409)
    if row["severity"] == severity:
        return _after(user_id, symptom_view(row), "records_update", changed=False)
    _audit("record_update", "symptom", symptom_id, f"severity={severity}")
    updated = repo.update_symptom_severity(user_id, symptom_id, severity)
    if updated is None:
        raise RecordsError("record_withdrawn", "This symptom changed in the meantime. Please reopen it.", 409)
    return _after(user_id, symptom_view(updated), "records_update")


def set_withdrawn(user_id: str, kind: str, record_id: str, withdrawn: bool) -> dict:
    if kind not in ("report", "symptom"):
        raise RecordsError("bad_kind", "kind must be report or symptom.", 422)
    repo = RecordsRepository()
    row = repo.get_report(user_id, record_id) if kind == "report" else repo.get_symptom(user_id, record_id)
    if row is None:
        raise RecordsError("record_not_found", f"I could not find that {kind}.", 404)
    view = report_view if kind == "report" else symptom_view
    if bool(row.get("withdrawn_at")) == withdrawn:         # already in the wanted state: nothing to do
        return _after(user_id, view(row), "records_withdraw" if withdrawn else "records_restore", changed=False)
    _audit("record_withdraw" if withdrawn else "record_restore", kind, record_id)
    updated = repo.set_withdrawn(kind, user_id, record_id, withdrawn)
    if updated is None:
        raise RecordsError("record_not_found", f"I could not find that {kind}.", 404)
    return _after(user_id, view(updated), "records_withdraw" if withdrawn else "records_restore")
