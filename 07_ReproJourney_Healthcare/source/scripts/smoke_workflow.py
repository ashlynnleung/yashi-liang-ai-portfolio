"""Minimal real end-to-end run as a patient: sign up -> upload -> confirm -> (auto) risk -> state -> chat -> a follow-up question,
plus two access checks (another visitor is refused, the other roles' endpoints are not on the patient address).

Uses the REAL database from .env, the REAL Ollama models and the real OCR/extraction, against a running API
(default http://127.0.0.1:8000, which is the patient address). It creates ONE throw-away patient through the normal
sign-up (email ...@demo.local) and deletes it at the end; it never touches other rows.
Agent 5 appends its normal audit events to data/audit_log.jsonl (append-only by design).

    python scripts/smoke_workflow.py [base_url] [out.json]
"""
import json
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # run from any folder, without PYTHONPATH

import httpx  # noqa: E402
import psycopg  # noqa: E402
import pymupdf  # noqa: E402

from config import settings  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else None

sid = str(uuid.uuid4())
log: dict = {}
uid = None


def short(d, *keys):
    return {k: d.get(k) for k in keys}


try:
    pdf = Path(tempfile.gettempdir()) / f"smoke_{sid[:8]}.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Antenatal check report\nDate: 2026-10-01\n"
                     "Blood pressure: 168/112 mmHg\nFasting glucose: 5.6 mmol/L\n"
                     "Platelets: 150.5\nHemoglobin: 10.2 g/dL\n"
                     "This line is long enough to count as a text layer for the extractor.")
    doc.save(pdf)
    doc.close()

    with httpx.Client(base_url=BASE, timeout=300) as http:       # the client keeps the login cookie
        r = http.post("/auth/register", json={
            "email": f"smoke-{sid[:10]}@demo.local", "password": "Smoke-Pass-2026", "display_name": "Smoke Test", "age": 31,
            "height_cm": 165, "weight_kg": 62, "gestational_week": 28, "allow_external_escalation": True, "allergies": []})
        if r.status_code != 200:
            sys.exit(f"Sign-up failed ({r.status_code}): {r.text[:200]}. Is the server running at {BASE} and is it the patient address?")
        uid = r.json()["user_id"]
        log["0_signup"] = {"http": r.status_code, "signed_in_as_me": http.get("/auth/me").json().get("user_id") == uid}

        with pdf.open("rb") as f:
            r = http.post("/upload", data={"user_id": uid, "session_id": sid},
                          files={"file": (pdf.name, f, "application/pdf")})
        up = r.json()
        log["1_upload"] = {"http": r.status_code, **short(up, "status", "summary", "next_action"),
                           "proposed": [(e["target_table"], e["operation_type"]) for e in up["evidence"]]}
        pending_ids = [e["pending_id"] for e in up["evidence"]]
        report_new = next(e["new_value"] for e in up["evidence"] if e["target_table"] == "reports")
        log["1_upload"]["extracted_data"] = report_new["extracted_data"]

        body = {"user_id": uid, "confirm_target": {"pending_ids": pending_ids}}
        r = http.post("/confirm", json=body)
        c1 = r.json()
        log["2_confirm"] = {"http": r.status_code, **short(c1, "status", "risk_level", "requires_human", "summary", "next_action"),
                            "workflow": c1["workflow"]}
        r = http.post("/confirm", json=body)
        c2 = r.json()
        log["3_confirm_again"] = {"http": r.status_code, **short(c2, "status", "summary"),
                                  "workflow": c2["workflow"]}

        st = http.get(f"/users/{uid}/state").json()
        log["4_state"] = {
            "report_metrics": st["reports"][0]["extracted_data"],
            "report_trust": short(st["reports"][0], "ocr_status", "ocr_confidence",
                                  "user_confirmation_status"),
            "risk_status": short(st["risk_status"], "level", "requires_human"),
            "pregnancy_week": st["pregnancy"]["gestational_week"],
        }

        r = http.post("/chat", json={"user_id": uid, "session_id": sid,
                                     "message": "My blood test result looks abnormal, should I worry?"})
        ch = r.json()
        log["5_chat_report_question"] = {
            "http": r.status_code, "steps": ch["workflow"]["steps"],
            "consult_status": ch.get("results", {}).get("consult", ch)["status"],
            "reply_starts_with": (ch.get("merged_summary") or ch["summary"])[:60],
            "consult_answer_after_notice": (ch.get("merged_summary") or ch["summary"]).split("\n\n", 1)[-1][:900],
            "consult_evidence_chunks": len(ch.get("results", {}).get("consult", ch)["evidence"]),
            "risk_check": {k: ch["risk_check"].get(k) for k in ("completed", "risk_level", "persisted")}
            if "risk_check" in ch else None}

        r = http.post("/chat", json={"user_id": uid, "session_id": sid,
                                     "message": "I have vaginal bleeding since this morning, is that normal?"})
        ch = r.json()
        log["6_chat_danger_signal"] = {
            "http": r.status_code, "steps": ch["workflow"]["steps"],
            "safety_notice": ch.get("safety_notice"),
            "summary_head": (ch.get("merged_summary") or ch.get("summary") or "")[:500],
            "basis": ch["risk_check"]["basis"], "persisted": ch["risk_check"]["persisted"],
            "escalation": ch["risk_check"]["escalation"],
            "external_notification": ch["workflow"]["external_notification"]}

        # the clarification loop: no allergy on file -> Pip asks; her reply goes back to the Consultant
        sid2 = str(uuid.uuid4())
        ask = http.post("/chat", json={"user_id": uid, "session_id": sid2, "message": "Is it safe for me to take ibuprofen?"}).json()
        reply = http.post("/chat", json={"user_id": uid, "session_id": sid2, "message": "No, I have no known drug allergies."}).json()
        log["7_follow_up"] = {"question_status": ask.get("status"), "question_next_action": ask.get("next_action"),
                              "reply_status": reply.get("status"), "reply_has_sources": bool(reply.get("evidence"))}

        # access: another visitor (no login) is refused; the other roles' endpoints are not on this address
        anon = httpx.Client(base_url=BASE, timeout=30)
        log["8_access"] = {"no_login_state_http": anon.get(f"/users/{uid}/state").status_code,
                           "no_login_chat_http": anon.post("/chat", json={"user_id": uid, "message": "hi", "session_id": sid}).status_code,
                           "audit_endpoint_on_patient_address_http": http.get("/audit/events").status_code,
                           "clinician_endpoint_on_patient_address_http": http.get("/clinician/handoffs").status_code}
        anon.close()

        with psycopg.connect(settings.database_url) as c:
            log["9_db_check"] = {
                "symptom_rows": c.execute("select count(*) from symptoms where user_id=%s", (uid,)).fetchone()[0],
                "report_rows": c.execute("select count(*) from reports where user_id=%s", (uid,)).fetchone()[0],
                "risk_status_rows": c.execute("select count(*) from risk_status where user_id=%s", (uid,)).fetchone()[0],
            }
finally:
    if uid:
        with psycopg.connect(settings.database_url) as c:
            c.execute("DELETE FROM audit_events WHERE user_id = %s", (uid,))
            c.execute("DELETE FROM users WHERE user_id = %s", (uid,))

text = json.dumps(log, indent=2, ensure_ascii=False, default=str)
print(text)
if OUT:
    OUT.write_text(text, encoding="utf-8")
