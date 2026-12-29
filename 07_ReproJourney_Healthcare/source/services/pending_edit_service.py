"""Correct a report card (still waiting for her OK) before it is saved: change numbers, add or remove one, rename, change the date.

Same rules as correcting a saved report in My records (known indicators only, plausible ranges, date not in the future, at least one
value), so a wrong OCR reading can be fixed on the spot and a typo cannot be saved. The proposal is marked `user_edited`; when she confirms
it, the report is stored as "edited by you".
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from repositories.pending_update_repo import PendingUpdateRepository
from services.records_service import MAX_TITLE, RecordsError, _clean_values, _int_or_none, _parse_date, editable_keys


def edit_report_proposal(user_id: str, pending_id: str, values: dict, title: Optional[str], report_date: Optional[str]) -> dict:
    repo = PendingUpdateRepository()
    row = repo.get_by_id(pending_id)
    if row is None or str(row["user_id"]) != user_id or row["target_table"] != "reports" or row["status"] != "pending":
        raise RecordsError("proposal_not_found", "I could not find that report waiting for your OK.", 404)
    nv: dict[str, Any] = dict(row["new_value"] or {})
    data = dict(nv.get("extracted_data") or {})
    current = {k: v for k, v in data.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    clean = _clean_values(values, current, editable_keys())

    try:
        was = date.fromisoformat(str(nv.get("report_date"))[:10])
    except ValueError:
        was = date.today()
    when = _parse_date(report_date, was)

    nv["extracted_data"] = {**{k: v for k, v in data.items() if k not in current}, **clean}   # text fields (hospital name ...) stay
    nv["report_date"] = when.isoformat()
    if title is not None:
        nv["report_title"] = (title.strip()[:MAX_TITLE] or None)
    nv["fetal_heart_rate"] = _int_or_none(clean.get("fetal_heart_rate"))
    nv["fetal_count"] = _int_or_none(clean.get("fetal_count"))
    nv["estimated_fetal_weight_g"] = _int_or_none(clean.get("estimated_fetal_weight_g"))
    nv["gestational_week_at_report"] = _int_or_none(clean.get("gestational_week"))
    nv["user_edited"] = True
    updated = repo.replace_new_value(pending_id, user_id, "reports", nv)
    if updated is None:
        raise RecordsError("proposal_not_found", "This report is no longer waiting for your OK.", 404)
    return updated
