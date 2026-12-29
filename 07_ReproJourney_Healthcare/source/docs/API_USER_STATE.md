# Read-only user state API

`GET /users/{user_id}/state` — one call for Dashboard / Timeline. Reuses
`repositories.state_loader.get_shared_state(user_id, strict=True)`; writes nothing.

| Status | Meaning |
|---|---|
| 200 | JSON snapshot (below) |
| 400 | `user_id` is not a UUID |
| 404 | no such user |
| 503 | a database read failed — **never** returned as "no records / no risk"; retry or show an error state |

The Agent chain still uses the tolerant `get_shared_state(user_id)` (a failed
sub-query degrades to empty); only this endpoint is strict.

## Shape

```json
{
  "user_id": "00000000-0000-0000-0000-000000000001",
  "profile":   {"age": 32, "display_name": "Demo Patient", "height_cm": 165.0, "weight_kg": 68.0,
                "bmi": null, "date_of_birth": null, "basic_profile": {}, "preferred_language": "en", "timezone": "Asia/Singapore"},
  "pregnancy": {"pregnancy_id": "…", "gestational_week": 26, "estimated_due_date": "2027-01-07",
                "is_high_risk": false, "risk_factors": [], "complications": [], "...": "…"},
  "medical_history": [{"history_id": "…", "record_type": "allergy", "allergen": "penicillin", "...": "…"}],
  "reports": [{
      "report_id": "…", "report_type": "ultrasound", "report_date": "2026-09-24",
      "extracted_data": {"systolic_bp": 168, "diastolic_bp": 112},
      "ocr_status": "completed", "ocr_confidence": 0.91,
      "user_confirmation_status": "confirmed", "user_confirmed_at": "2026-10-01T14:34:20Z",
      "verified_by_clinician": false, "has_abnormal_findings": false, "abnormal_findings": [],
      "gestational_week_at_report": 25, "fetal_count": 1, "fetal_heart_rate": 145,
      "estimated_fetal_weight_g": null, "report_title": null, "hospital_name": null, "department": null
  }],
  "symptoms": [{"symptom_id": "…", "symptom": "headache", "severity": "unknown", "timestamp": "…",
                "user_confirmation_status": "confirmed", "user_confirmed_at": "…",
                "is_red_flag": false, "risk_level": "UNKNOWN", "requires_human": false, "...": "…"}],
  "mood": null,                      // reserved, NOT implemented
  "appointments": [],                // reserved, NOT implemented
  "consultation_history": [{"consultation_id": "…", "query": "…", "response": "…", "evidence": [],
                            "timestamp": "…", "clarification_round": 0, "turn_index": 0, "...": "…"}],
  "risk_status": {"level": "UNKNOWN", "reasons": [], "requires_human": false, "assessed_at": null, "...": "…"},
  "follow_up": {"pending_updates_count": 0, "human_review_pending_count": 0, "missing_info_count": 0},
  "consent": {"allow_record_storage": true, "allow_external_escalation": true,
              "allow_family_notification": false, "consent_given_at": null, "consent_version": null},
  "meta": {"generated_at": "2026-10-01T14:40:00+00:00", "not_implemented": ["mood", "appointments"]}
}
```

Left out on purpose: `reports[].source_file` (server file path), `ocr_raw_text`
(never loaded into state), `consultation_history[].context_window`, e-mail and
any credential. Dates are ISO strings, numerics are JSON numbers, UUIDs are strings.

Front-end notes:
* `mood` and `appointments` are placeholders — do not present them as working features.
* `follow_up.pending_updates_count` > 0 means confirmation cards are waiting; list them with the existing `GET /pending/{user_id}`.
* After `POST /confirm` re-fetch this endpoint (trust-and-reload).

## Try it

```powershell
curl http://127.0.0.1:8000/users/00000000-0000-0000-0000-000000000001/state
```
(`/docs` shows it under the `state` tag.)
