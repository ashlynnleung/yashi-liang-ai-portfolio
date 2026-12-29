"""Build the HL7 FHIR R4 Bundle a patient shares with a clinician (pure functions, no I/O).

Contents are limited on purpose (data minimisation):
* pseudonymous Patient only (salted hash id, gender): no name, contact, birth date or e-mail;
* only reports/symptoms the USER CONFIRMED, each noted "patient-confirmed, not clinician-verified";
* units come from the key convention used by extraction. A value whose unit is not stated or not supported is
  sent as text with that explanation, never as a number with a guessed unit;
* the Agent 4 result as a RiskAssessment (level + rule ids), plus a ServiceRequest asking for a clinician look.
The same module reads a bundle back into a small summary for the clinician queue and for the patient's
"what was shared" list, so the screen always matches what was really sent.
"""
from __future__ import annotations

import hashlib
import hmac
from datetime import date, datetime
from typing import Any, Optional

from agents.report_context import TRUSTED_CONFIRMATIONS, unit_for
from schemas.shared_state import ReportItem, SharedUserState, SymptomItem

LOINC = "http://loinc.org"
UCUM = "http://unitsofmeasure.org"
RISK_PROB = "http://terminology.hl7.org/CodeSystem/risk-probability"
NOT_VERIFIED = "Patient-confirmed; extracted automatically; not clinician-verified."

MAX_REPORTS = 3
MAX_SYMPTOMS = 5
MAX_WORDS = 1000
WORDS_PREFIX = "Patient's own words: "
TRUSTED_SYMPTOM_STATUSES = {"confirmed", "auto_confirmed"}

# key -> (LOINC code, display, UCUM unit). Only codes we are sure about; everything else is text-coded.
_CODED = {
    "fasting_glucose": ("14771-0", "Fasting glucose [Moles/volume] in Serum or Plasma", "mmol/L"),
    "hemoglobin_g_dl": ("718-7", "Hemoglobin [Mass/volume] in Blood", "g/dL"),
    "platelet_count_k_ul": ("777-3", "Platelets [#/volume] in Blood", "10*3/uL"),
    "wbc_k_ul": ("6690-2", "Leukocytes [#/volume] in Blood by Automated count", "10*3/uL"),
    "rbc_million_ul": ("789-8", "Erythrocytes [#/volume] in Blood by Automated count", "10*6/uL"),
    "hematocrit_pct": ("4544-3", "Hematocrit [Volume Fraction] of Blood by Automated count", "%"),
    "mcv_fl": ("787-2", "MCV [Entitic volume] by Automated count", "fL"),
    "mch_pg": ("785-6", "MCH [Entitic mass] by Automated count", "pg"),
    "mchc_g_dl": ("786-4", "MCHC [Mass/volume] by Automated count", "g/dL"),
    "rdw_cv_pct": ("788-0", "Erythrocyte distribution width [Ratio] by Automated count", "%"),
    "mpv_fl": ("32623-1", "Platelet mean volume [Entitic volume] in Blood by Automated count", "fL"),
}
_UCUM = {"mmHg": "mm[Hg]", "10^3/uL": "10*3/uL", "10^6/uL": "10*6/uL", "bpm": "/min",
         "weeks": "wk", "days": "d"}
_SKIP_KEYS = {"report_date", "hospital_name", "gestational_week", "gestational_day"}
_BP = ("systolic_bp", "diastolic_bp")
_RISK_CODE = {"HIGH": "high", "MODERATE": "moderate", "LOW": "low"}


def pseudonym(user_id: str, salt: str) -> str:
    """Stable id for the clinician side; reveals nothing about the real user id."""
    digest = hmac.new(salt.encode(), str(user_id).encode(), hashlib.sha256).hexdigest()
    return "pt-" + digest[:8]


def _iso(value: Any) -> Optional[str]:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value) if value else None


def _quantity(value: Any, key_unit: Optional[str]) -> dict:
    q: dict[str, Any] = {"value": value}
    if key_unit:
        q.update(unit=key_unit, system=UCUM, code=_UCUM.get(key_unit, key_unit))
    return q


def _observation(oid: str, pid: str, key: str, value: Any, effective: Optional[str]) -> dict:
    res: dict[str, Any] = {"resourceType": "Observation", "id": oid, "status": "preliminary",
                           "subject": {"reference": f"Patient/{pid}"}}
    if effective:
        res["effectiveDateTime"] = effective
    note = NOT_VERIFIED
    if key.endswith("_unit_unknown") or key.endswith("_unit_unsupported"):
        base = key.rsplit("_unit_", 1)[0]
        why = "unit not stated on the report" if key.endswith("unknown") else "unit not supported"
        res["code"] = {"text": base.replace("_", " ")}
        res["valueString"] = str(value)
        note += f" Unit not interpretable ({why}); no unit assumed."
    elif key in _CODED:
        code, display, ucum = _CODED[key]
        res["code"] = {"coding": [{"system": LOINC, "code": code, "display": display}], "text": key}
        res["valueQuantity"] = {"value": value, "unit": ucum, "system": UCUM, "code": ucum}
    else:
        res["code"] = {"text": key}
        unit = unit_for(key)
        if unit:
            res["valueQuantity"] = _quantity(value, unit)
        else:
            res["valueString"] = str(value)
            note += " Unit not stated; no unit assumed."
    res["note"] = [{"text": note}]
    return res


def _report_observations(report: ReportItem, pid: str, start: int) -> list[dict]:
    effective = _iso(report.report_date)
    data = report.extracted_data or {}
    out: list[dict] = []
    n = start
    if all(isinstance(data.get(k), (int, float)) and not isinstance(data.get(k), bool) for k in _BP):
        out.append({
            "resourceType": "Observation", "id": f"obs-{n}", "status": "preliminary",
            "subject": {"reference": f"Patient/{pid}"}, "effectiveDateTime": effective,
            "code": {"coding": [{"system": LOINC, "code": "85354-9", "display": "Blood pressure panel"}]},
            "component": [
                {"code": {"coding": [{"system": LOINC, "code": "8480-6", "display": "Systolic blood pressure"}]},
                 "valueQuantity": _quantity(data["systolic_bp"], "mmHg")},
                {"code": {"coding": [{"system": LOINC, "code": "8462-4", "display": "Diastolic blood pressure"}]},
                 "valueQuantity": _quantity(data["diastolic_bp"], "mmHg")},
            ],
            "note": [{"text": NOT_VERIFIED}],
        })
        n += 1
    for key, value in data.items():
        if key in _SKIP_KEYS or key in _BP or value is None or isinstance(value, (bool, dict, list)):
            continue
        if isinstance(value, str) and not (key.endswith("_unit_unknown") or key.endswith("_unit_unsupported")):
            continue
        out.append(_observation(f"obs-{n}", pid, key, value, effective))
        n += 1
    return out


def _condition(cid: str, pid: str, s: SymptomItem) -> dict:
    res: dict[str, Any] = {
        "resourceType": "Condition", "id": cid, "subject": {"reference": f"Patient/{pid}"},
        "clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "active"}]},
        "verificationStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status", "code": "unconfirmed"}]},
        "code": {"text": s.symptom},
        "recordedDate": _iso(s.timestamp),
        "note": [{"text": "Patient-reported symptom, confirmed by the patient; not clinician-verified."}],
    }
    if s.user_description:
        res["note"].append({"text": f"{WORDS_PREFIX}{s.user_description.strip()[:MAX_WORDS]}"})
    if s.severity and s.severity != "unknown":
        res["severity"] = {"text": s.severity}
    return res


def build_bundle(
    state: SharedUserState, risk: dict, *, handoff_id: str, salt: str, now: datetime,
    trigger: str = "patient",
) -> dict:
    """The Bundle to send. ``risk`` is the current risk_status row (level, reasons, risk_status_id, assessed_at)."""
    pid = pseudonym(state.user_id, salt)
    level = str(risk.get("level") or "UNKNOWN")
    rule_ids = [str(r) for r in (risk.get("reasons") or [])]
    entries: list[dict] = [{"resource": {"resourceType": "Patient", "id": pid, "gender": "female"}}]
    obs_ids: list[str] = []

    if state.pregnancy and state.pregnancy.gestational_week is not None:
        entries.append({"resource": {
            "resourceType": "Observation", "id": "obs-ga", "status": "preliminary",
            "subject": {"reference": f"Patient/{pid}"},
            "code": {"coding": [{"system": LOINC, "code": "11884-4", "display": "Gestational age Estimated"}]},
            "valueQuantity": {"value": state.pregnancy.gestational_week, "unit": "wk", "system": UCUM, "code": "wk"}}})
        obs_ids.append("obs-ga")

    reports = [r for r in state.reports if r.user_confirmation_status in TRUSTED_CONFIRMATIONS and r.extracted_data]
    reports.sort(key=lambda r: r.report_date, reverse=True)
    counter = 1
    for report in reports[:MAX_REPORTS]:
        for res in _report_observations(report, pid, counter):
            entries.append({"resource": res})
            obs_ids.append(res["id"])
            counter += 1

    symptoms = [s for s in state.symptoms if s.user_confirmation_status in TRUSTED_SYMPTOM_STATUSES]
    symptoms.sort(key=lambda s: s.timestamp, reverse=True)
    for i, s in enumerate(symptoms[:MAX_SYMPTOMS], start=1):
        entries.append({"resource": _condition(f"cond-{i}", pid, s)})

    assessment: dict[str, Any] = {
        "resourceType": "RiskAssessment", "id": "risk-1", "status": "final",
        "subject": {"reference": f"Patient/{pid}"},
        "occurrenceDateTime": _iso(risk.get("assessed_at")) or now.isoformat(),
        "method": {"text": "ReproJourney rule table v1 (rule-based; not a diagnosis)"},
        "basis": [{"reference": f"Observation/{i}"} for i in obs_ids],
        "note": [{"text": "Rules triggered: " + (", ".join(rule_ids) if rule_ids else "none listed")
                  + ". Not a diagnosis."}],
    }
    if level in _RISK_CODE:
        assessment["prediction"] = [{"qualitativeRisk": {
            "coding": [{"system": RISK_PROB, "code": _RISK_CODE[level]}], "text": level}}]
    entries.append({"resource": assessment})

    entries.append({"resource": {
        "resourceType": "ServiceRequest", "id": "req-1", "status": "active", "intent": "proposal",
        "priority": "urgent" if level == "HIGH" else "routine",
        "subject": {"reference": f"Patient/{pid}"}, "authoredOn": now.isoformat(),
        "requester": {"display": "ReproJourney (automated, rule-based)"},
        "reasonCode": [{"text": f"{level} risk by rule table: please review"}],
        "note": [{"text": ("Shared automatically under the patient's standing consent (high-risk result). "
                          if trigger == "auto" else "Sent by the patient with their consent. ")
                         + "Short reply requested."}]}})

    for e in entries:
        r = e["resource"]
        e["fullUrl"] = f"{r['resourceType']}/{r['id']}"
    return {"resourceType": "Bundle", "id": str(handoff_id), "type": "collection",
            "timestamp": now.isoformat(), "entry": entries}


def reply_communication(handoff_id: str, bundle: dict, note: str, reviewer_id: str, when: datetime) -> dict:
    """FHIR Communication for the clinician's short reply (clinician -> patient)."""
    patient = next(e["resource"]["id"] for e in bundle["entry"] if e["resource"]["resourceType"] == "Patient")
    return {"resourceType": "Communication", "id": f"reply-{handoff_id}", "status": "completed",
            "subject": {"reference": f"Patient/{patient}"},
            "basedOn": [{"reference": f"ServiceRequest/req-1"}],
            "sender": {"display": reviewer_id}, "sent": when.isoformat(),
            "payload": [{"contentString": note}]}


# ---- reading a bundle back --------------------------------------------------------------------------------
_UNIT_SUFFIXES = ("_g_dl", "_mg_dl", "_mmol_l", "_k_ul", "_million_ul", "_u_l", "_miu_l", "_ng_dl", "_pct", "_mm", "_g")


def _friendly(name: str) -> str:
    """'hemoglobin_g_dl' -> 'Hemoglobin' (the unit is shown in its own field)."""
    for suffix in _UNIT_SUFFIXES:
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    name = name.replace("_", " ").strip()
    return name[:1].upper() + name[1:]


def summarize_bundle(bundle: dict) -> dict:
    """Plain summary of what a bundle contains (used by both the clinician and patient screens)."""
    observations, symptoms = [], []
    week = level = None
    rule_note = ""
    for e in bundle.get("entry", []):
        r = e["resource"]
        t = r["resourceType"]
        if t == "Observation":
            code = r.get("code", {})
            coded = (code.get("coding") or [{}])[0].get("code")
            if coded == "11884-4":
                week = r["valueQuantity"]["value"]
            elif "component" in r:
                parts = {c["code"]["coding"][0]["code"]: c["valueQuantity"] for c in r["component"]}
                observations.append({"indicator": "Blood pressure", "value": f"{parts['8480-6']['value']}/{parts['8462-4']['value']}",
                                     "unit": "mmHg", "date": r.get("effectiveDateTime")})
            else:
                q = r.get("valueQuantity")
                observations.append({
                    "indicator": _friendly(code.get("text") or code.get("coding", [{}])[0].get("display") or "observation"),
                    "value": str(q["value"]) if q else r.get("valueString"),
                    "unit": q.get("unit") if q else None, "date": r.get("effectiveDateTime")})
        elif t == "Condition":
            words = next((n["text"][len(WORDS_PREFIX):] for n in r.get("note", []) if n.get("text", "").startswith(WORDS_PREFIX)), None)
            symptoms.append({"symptom": r["code"]["text"], "severity": (r.get("severity") or {}).get("text"),
                             "recorded": r.get("recordedDate"), "words": words})
        elif t == "RiskAssessment":
            level = (r.get("prediction") or [{}])[0].get("qualitativeRisk", {}).get("text")
            rule_note = (r.get("note") or [{}])[0].get("text", "")
    rules = []
    if rule_note.startswith("Rules triggered:"):
        rules = [x.strip() for x in rule_note[len("Rules triggered:"):].split(".")[0].split(",") if x.strip() and x.strip() != "none listed"]
    return {"gestational_week": week, "risk_level": level, "rule_ids": rules,
            "observations": observations, "symptoms": symptoms}


def shared_items(bundle: dict) -> list[str]:
    """Short human-readable list of what was shared (shown to the patient before and after sending)."""
    s = summarize_bundle(bundle)
    items = []
    if s["gestational_week"] is not None:
        items.append(f"Week {s['gestational_week']} of pregnancy")
    for o in s["observations"]:
        unit = f" {o['unit']}" if o["unit"] else " (unit not stated)"
        items.append(f"{o['indicator']}: {o['value']}{unit}")
    for c in s["symptoms"]:
        items.append(f"Symptom you saved: {c['symptom']}" + (f" ({c['severity']})" if c["severity"] else ""))
    for words in dict.fromkeys(c["words"] for c in s["symptoms"] if c["words"]):      # the same message may sit under several symptoms
        items.append(f"Your words, exactly as you wrote them: “{words}”")
    items.append(f"Risk rating: {s['risk_level']}" + (f" ({', '.join(s['rule_ids'])})" if s["rule_ids"] else ""))
    return items
