# Workflow API: confirm → risk, and chat risk check (Batch 2A)

All fields below are **additive**; existing keys keep their meaning. Examples are real responses from
`scripts/smoke_workflow.py` (real PostgreSQL + Ollama + extraction; long texts shortened with `…`).

## `workflow` (every `AgentOutput` from the Orchestrator)

```
workflow.request_id            same request_id as the call
workflow.steps[]               ONLY steps that ran (or were deliberately skipped) — never "pretend done"
  {step, agent, status: completed|failed|skipped|no_change|not_run, ...extra}
workflow.records_saved         true only if this call really saved something
workflow.partial_success       true = record saved BUT the follow-up risk assessment did not complete
workflow.risk_assessment       {performed, completed, risk_level, requires_human, summary, next_action,
                                evidence[], persisted | reason | error}
workflow.external_notification {sent: false, simulated_by_mock: bool}   // real notifications are never sent
```

## `POST /confirm` (`{"user_id", "confirm_target": {"pending_ids":[…]} | {"request_id":…}}`)

If the call **saved a report or symptom**, the Orchestrator reloads state (strict read) and runs Agent 4 + 5.
Nothing is assessed for duplicate confirms, expired/rejected/failed confirms, or profile-only changes.

First confirm (BP 168/112 mmHg, fasting glucose 5.6 mmol/L in the uploaded report):
```json
{
  "agent": "health_record", "status": "escalate", "risk_level": "HIGH", "requires_human": true,
  "summary": "1 pending change(s) confirmed and applied.\n\nRisk check: This assessment matched a high-risk rule; contact your obstetrician or go to the hospital for assessment soon. Triggered by: Systolic blood pressure is in the severe range; …",
  "next_action": ["Contact your obstetrician or go to the hospital soon to have your blood pressure assessed", "…"],
  "state_update": {"reports": [{"report_id": "98bc80a4-…", "user_confirmation_status": "confirmed", "…": "…"}], "risk_status": {"level": "HIGH", "…": "…"}},
  "workflow": {
    "request_id": "req_…",
    "steps": [
      {"step": "confirm_update",   "agent": "health_record", "status": "completed", "records_saved": true},
      {"step": "reload_state",     "agent": "orchestrator",  "status": "completed"},
      {"step": "assess_risk",      "agent": "risk",          "status": "completed", "risk_level": "HIGH", "agent_status": "escalate"},
      {"step": "governance_audit", "agent": "governance",    "status": "completed"}
    ],
    "records_saved": true, "partial_success": false,
    "external_notification": {"sent": false, "simulated_by_mock": true},
    "risk_assessment": {"performed": true, "completed": true, "agent_status": "escalate", "risk_level": "HIGH",
                        "requires_human": true, "summary": "…", "next_action": ["…"], "evidence": ["…"], "persisted": true}
  }
}
```
`status` is `"escalate"` only when Agent 4 escalates; otherwise it stays the confirm's `"success"`.
`simulated_by_mock: true` means Agent 5's **mock** notifier ran (consent was on file); nobody was contacted.
The UI must not say "doctor notified".

Same confirm sent again (double click):
```json
{"status": "needs_info", "summary": "No pending changes to confirm. They may already have been processed, or do not exist.",
 "workflow": {"steps": [{"step": "confirm_update", "status": "no_change", "records_saved": false},
                        {"step": "assess_risk", "status": "skipped", "reason": "confirm did not save anything (status=needs_info)"}],
              "records_saved": false, "partial_success": false,
              "risk_assessment": {"performed": false, "completed": false, "reason": "…"}}}
```

Record saved but assessment failed (tested with Agent 4 forced to crash; the confirm is never re-run or rolled back):
```json
{"status": "success", "risk_level": "UNKNOWN",
 "summary": "1 pending change(s) confirmed and applied. Your record was saved, but the risk assessment could not be completed. This is not a low-risk result; please retry, and contact your care provider if you have concerns.",
 "next_action": ["retry_risk_assessment"],
 "workflow": {"records_saved": true, "partial_success": true,
              "steps": ["…", {"step": "assess_risk", "agent": "risk", "status": "failed", "error": "…"}],
              "risk_assessment": {"performed": true, "completed": false, "error": "…", "risk_level": "UNKNOWN"}}}
```
Retry the assessment with `POST /agent/run {"user_id", "task": "assess_risk"}`. Do not re-send the confirm.

## `POST /agent/run` with `task: "assess_risk"`
State is now read **strictly**. If any part cannot be read:
`{"status": "error", "error": "risk_assessment_unavailable", "risk_level": "UNKNOWN", "summary": "Risk assessment unavailable: … This is not a low-risk result."}`

## `POST /chat`
The risk check runs **first** (independent of whether consult/extract succeed) when the message mentions a
symptom from Agent 4's own catalogue, asks about results/reports, or triggers `extract_from_message`.
Unrelated questions (e.g. "what prenatal vitamin…") get no `risk_check`.

Input to the check = the user's confirmed records + this turn's symptoms as **unconfirmed** temporary input
(negation-guarded: "no bleeding" is ignored). The turn's symptoms are **not** written to the record and the
check writes **no** `risk_status`, runs **no** escalation/consent step. Agent 5 only records the audit event.

New top-level keys (shape of the reply — single AgentOutput dump or composite dict — is unchanged):
```
risk_check   {performed, completed, risk_level, requires_human, agent_status, summary, next_action[], evidence[],
              basis{confirmed_records_used, unconfirmed_message_symptoms[{symptom,severity,matched_text}], note},
              persisted:false, escalation{executed:false,reason}, external_notification, error?}
safety_notice {level, text}      only for HIGH / MODERATE — its text is also placed FIRST in summary / merged_summary
risk_level, requires_human       copied to the top level when the check completed
workflow     {request_id, steps[...], external_notification}
```
Real response for "I have vaginal bleeding since this morning, is that normal?" (user already has a confirmed
BP 168/112 report):
```json
{
  "merged_summary": "[Risk notice: HIGH] This assessment matched a high-risk rule; contact your obstetrician or go to the hospital for assessment soon. Triggered by: A high-risk symptom that needs prompt assessment is present; Systolic blood pressure is in the severe range; … Suggested next steps: Contact your obstetrician or go to the hospital for assessment soon. (Based partly on symptoms from this message, which have not been saved to your record.)\n\n<consult answer…>",
  "safety_notice": {"level": "HIGH", "text": "[Risk notice: HIGH] …"},
  "risk_check": {
    "completed": true, "risk_level": "HIGH", "persisted": false,
    "basis": {"confirmed_records_used": true,
              "unconfirmed_message_symptoms": [{"symptom": "vaginal bleeding", "severity": "unknown", "matched_text": "vaginal bleeding"}],
              "note": "Symptoms mentioned in this message are unconfirmed and were NOT saved; they were only used as temporary input to the risk check."},
    "escalation": {"executed": false, "reason": "chat-turn check does not escalate"},
    "external_notification": {"sent": false, "simulated_by_mock": false}
  },
  "workflow": {"steps": [{"step": "risk_check", "agent": "risk", "status": "completed", "risk_level": "HIGH"},
                         {"step": "consult", "agent": "consultant", "status": "completed"},
                         {"step": "extract_from_message", "agent": "health_record", "status": "completed"}]},
  "merged_pending_changes": ["…proposal awaiting confirmation…"]
}
```
If records cannot be read: `risk_check = {"completed": false, "risk_level": "UNKNOWN", "error": "state_unavailable",
"summary": "Risk check unavailable: your records could not be read. This is not a low-risk result."}`
(no `safety_notice`; the UI must show the summary, not an "all clear").

## Front-end rules of thumb
* Show `safety_notice.text` (or the start of `summary`) prominently **before** any consult answer.
* `workflow.partial_success` or `risk_check.completed == false` → show "not assessed", never "low risk".
* Only `workflow.steps` entries are things that happened. `external_notification.sent` is always `false`.
* After `/confirm`, re-fetch `GET /users/{id}/state` (see `API_USER_STATE.md`).
