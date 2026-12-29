# Doctor hand-off and audit APIs (batches 3A + 3B, implemented)

**Batch 3B decisions:** one short reply per hand-off; the clinician sees a pseudonymous id only; **high risk + the user's
standing consent => the summary is shared with a clinician automatically** (the patient tap remains as an idempotent
fallback); consultant (Agent 3) answers are written to the audit trail, so one request can be followed end to end.

Examples are real responses from `scripts/smoke_handoff_audit.py` (real PostgreSQL, real Agents 2/4/5 and consent
gate; only the clinician gateway and Agent 5's notifier are mocks). Long values shortened with `…`.

## Roles (demo-grade, not real authentication)
| Role | Endpoints | How |
|---|---|---|
| patient | `/users/{id}/handoff`, `/users/{id}/handoffs` (and all existing endpoints) | no login yet (unchanged) |
| clinician | `/clinician/*` | `Authorization: Bearer $CLINICIAN_TOKEN` |
| auditor | `/audit/*` | `Authorization: Bearer $AUDITOR_TOKEN` |

401 = missing/malformed header · 403 = wrong token or the other role's token · 503 = that role's token is not set on
the server (fail closed). Generate tokens and put them in `.env` (never commit):
```powershell
"CLINICIAN_TOKEN=" + ([guid]::NewGuid().ToString('N')+[guid]::NewGuid().ToString('N'))
"AUDITOR_TOKEN="   + ([guid]::NewGuid().ToString('N')+[guid]::NewGuid().ToString('N'))
```

## Automatic hand-off (default path)
After a **persisted** HIGH assessment (`POST /confirm` that saved a report/symptom, or `POST /agent/run` with `assess_risk`),
the Orchestrator reuses the consent result Agent 5 just produced (one `consent_check`, not two) and, if it is `allowed`,
creates the hand-off itself. The reply carries `workflow.handoff` and a `clinician_handoff` step:
```json
"workflow": {"steps": ["confirm_update","reload_state","assess_risk","governance_audit","clinician_handoff"],
  "handoff": {"performed": true, "trigger": "auto", "handoff_id": "a2d7de0e-…", "status": "pending",
              "shared": ["Week 28 of pregnancy","Blood pressure: 168/112 mmHg","Fasting glucose: 5.6 mmol/L",
                         "Hemoglobin: 10.2 g/dL","Risk rating: HIGH (R-RP-06)"],
              "delivery": {"delivered_to_real_clinician": false, "simulated_by_mock": true, "receipt_id": "mockgw_0001"}}}
```
Not performed (`handoff.performed=false`, with `reason`, the saved record and risk result are untouched):
`consent_denied` · `consent_pending` (never asked) · `already_waiting_for_a_doctor` (no second hand-off while one is
unanswered) · `already_reviewed_at_this_level` (HIGH unchanged since a doctor replied) · `not_high_risk` ·
`gateway_failed` (snapshot saved; the patient tap below retries delivery) · `handoff_failed`.
The chat-turn risk check **never** shares (it works on unconfirmed text).

## Patient: share a summary with a clinician (manual fallback, idempotent)
`POST /users/{user_id}/handoff` (no body) — only when the **current** risk is HIGH and the user's consent for
`external_escalation` is on (checked and audited by Agent 5). Repeating it, or calling it after the automatic hand-off,
returns the same hand-off (`already_sent: true`); every hand-off view has `trigger: "auto" | "patient"`.
```json
{ "handoff_id": "2d5daeb3-…", "status": "pending", "sent_at": "…", "risk_level": "HIGH",
  "shared": ["Week 28 of pregnancy", "Blood pressure: 168/112 mmHg", "Fasting glucose: 5.6 mmol/L",
             "Hemoglobin: 10.2 g/dL", "Risk rating: HIGH (R-RP-06)"],
  "delivery": {"delivered_to_real_clinician": false, "simulated_by_mock": true, "receipt_id": "mockgw_0001"},
  "reply": null, "already_sent": false, "audit_recorded": true }
```
Errors (`detail: {code, message}`): `403 consent_denied | consent_pending` · `409 no_assessment | not_high_risk` ·
`503 state_unavailable` · `502 gateway_failed` (the snapshot is saved; tap again to retry delivery) ·
`502 governance_failed` · `404 user_not_found` · `400` bad id.
The `shared` list is generated from the very bundle that was sent, so the confirmation screen can show it.

`GET /users/{user_id}/handoffs` → `{"handoffs": [ {same fields as above (incl. `trigger`), "reply": null | {note, reviewer_id, replied_at,
label: "Short note from a clinician. Not a diagnosis or prescription."}} ]}`.
Also: `GET /users/{id}/state` → `follow_up.human_review_pending_count` is 1 while waiting, 0 after the reply.

## Clinician
* `GET /clinician/handoffs?status=pending|replied&limit=50` → `{"handoffs":[{handoff_id, patient:"pt-d68c47f0", risk_level,
  gestational_week, rule_ids, sent_at, status, trigger}]}` (pseudonymous id only; never the real user id).
* `GET /clinician/handoffs/{id}` → the item plus `summary` {gestational_week, risk_level, rule_ids,
  observations:[{indicator,value,unit,date}], symptoms:[{symptom,severity,recorded}]}, `reply`, `fhir_path`, `note`.
* `GET /clinician/handoffs/{id}/fhir` → the stored **HL7 FHIR R4 Bundle** (type `collection`): Patient (pseudonym),
  Observation (gestational age 11884-4, BP panel 85354-9 with 8480-6/8462-4, fasting glucose 14771-0, hemoglobin 718-7,
  platelets 777-3, other values text-coded), Condition (`verificationStatus=unconfirmed`), RiskAssessment, ServiceRequest.
  Only user-confirmed data; a value without a known unit is sent as text, never as a number with a guessed unit.
* `POST /clinician/handoffs/{id}/reply` `{"reviewer_id": "Dr Lim", "note": "…"}` (note ≤ 1000 chars) → detail +
  `reply_fhir` (a FHIR `Communication`). One reply per hand-off: second reply → `409 already_replied`.
  Updates the existing `risk_status` columns (`human_review_status=completed`, `human_review_notes`, `human_reviewer_id`,
  `escalation_status=acknowledged`).

## Auditor (read-only; decisions and data-access paths only: no health values, user ids, session ids or names)
* `GET /audit/events?request_id&agent&risk_level&action&since&until&human_required&limit` → `{matched, returned, limit,
  events:[standard 10 fields]}` newest first. `since/until` are ISO-8601 (422 otherwise). `limit` 1–500.
* `GET /audit/stats?…same filters` → `{total, by_agent, by_risk_level, by_action, escalations, denied}`.
* `GET /audit/integrity` → `{ok, records_checked, broken_seq, problem, skipped_lines}` (hash-chain verification; a
  tampered line is reported with its sequence number).
* `GET /audit/consents` → `{counts:{allowed,denied,pending}, events:[… , result]}`.
* `GET /audit/requests/{request_id}` → **one complete request**: orchestrator, consultant (Agent 3), risk, governance
  events from the hash-chained log plus record-keeping (Agent 2) events from the database mirror
  (`source_store: governance_log | database`), and its proposal rows (`target_table, operation_type, status`, no values).
  Consultant events (`consult_answer | consult_clarification | consult_low_evidence | consult_fallback | consult_failed`)
  carry field **paths** used, the guideline **document names** in `source`, and `consultation_id` in `decision`; never the
  question or the answer text. `known_gaps` now only says Agent 2 events are database-only (outside the hash chain).
Every audit read writes its own event (`query_audit`, `verify_audit_chain`), so a dashboard that auto-refreshes
produces events; refresh on demand or at a slow interval.

## Real-run trace (abridged)
confirm → `status: escalate`, steps `confirm_update → reload_state → assess_risk → governance_audit` ·
share → 200 · share again → `already_sent: true` · clinician queue without token → 401 · FHIR bundle has
Patient/Observation×4/RiskAssessment/ServiceRequest, `leaks_user_id: false` · reply → 200 · patient sees the reply ·
`human_review_pending_count` 1 → 0 · audit newest actions: `clinician_reply_recorded`, `clinician_handoff_created`,
`mock_notify`, `consent_check` · integrity `ok: true` · auditor with the clinician token → 403.

## Honest limits
* One reply per hand-off (no thread). Role gate is a shared token per role, no accounts or expiry.
* The gateway is a mock: nothing reaches a real clinician. A real one needs a new `ClinicianGateway` implementation
  and a deliberate config change (`CLINICIAN_GATEWAY` accepts only `mock`).
* Only a HIGH current assessment can be shared; the chat-turn check still never escalates on unconfirmed text.
* Audit gap: the hash chain covers the governance log (Agents 3/4/5 and the orchestrator); Agent 2's record-keeping events live in the database mirror only.

---

## Demo mode endpoints (`DEMO_AUTOLOGIN=1`, this computer only; 404 when off)
* `GET /demo/status` → `{"enabled": true|false}` (never an error; false also for non-local callers).
* `POST /demo/login` `{"role": "clinician"|"auditor"}` → `{role, token, note}`; 503 if that role has no token configured;
  403 for non-local or cross-site calls; the hand-out is audited first (`demo_login`, no token in the event).
* `POST /demo/new-user` `{"consent": true, "name": "Demo Mum", "week": 26}` → `{user_id, consent_to_share, app_url}`
  (insert-only: pregnancy, penicillin allergy, consent answered either way).
Static pages: `/portal/` (the patient welcome page: create profile / log in / sample profile) and `/shared/demo-nav.js` (the quick-access notice + one-click sign-in on the clinician and audit pages). Each role has its own host name (see `api/role_split.py`).

---

## Batch 7 changes
* `POST /users/{user_id}/handoff` (patient): allowed when the current risk is **MODERATE or HIGH**; 409 `risk_not_elevated` below that. If a summary is still waiting for a doctor,
  the call returns that one (`already_sent: true`) instead of creating another.
* `PUT /users/{user_id}/consent` `{"allow_external_escalation": true|false}` -> `{allow_external_escalation, consent_given_at}`. Audited first as `consent_update`;
  400 bad id, 404 unknown user, 422 bad body, 503 `audit_unavailable` (nothing changed).

## My records (batch 9, patient side)
* `GET /users/{user_id}/records` -> `{reports, symptoms, counts}` (confirmed records only, withdrawn ones included with `withdrawn_at`).
* `PUT /users/{user_id}/records/reports/{report_id}` `{values: {indicator: number}, title?, report_date?}` replaces the numbers (complete set). 422 `no_values|unknown_indicator|bad_value|implausible_value|bad_date`, 404 `record_not_found`, 409 `record_withdrawn`, 503 `audit_unavailable`.
* `PUT /users/{user_id}/records/symptoms/{symptom_id}` `{severity}`.
* `POST /users/{user_id}/records/{report|symptom}/{id}/withdraw` and `/restore`. All mutating calls answer `{record, changed, risk, earlier_summary_shared}`; `risk` is the fresh assessment (and `risk.handoff` if a summary was shared automatically).
