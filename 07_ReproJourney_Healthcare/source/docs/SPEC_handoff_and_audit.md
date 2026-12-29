# Spec: clinician hand-off, doctor reply, audit console — IMPLEMENTED in batch 3A

STATUS (2026-10-02): implemented and tested; see docs/API_HANDOFF_AUDIT.md (endpoints, real responses) and docs/CHANGES_batch3A.md (files, deviations). One deviation from section 2: a new table clinician_handoffs stores the frozen Bundle and reply (the risk_status columns are still updated). Open questions in section 6 were later answered by the project lead (batch 3B): one reply per hand-off; pseudonymous id only; **automatic share on HIGH risk when the user has consented** (patient tap kept as an idempotent fallback); **Agent 3 consultations are written to the audit trail** so a request can be traced end to end.

Original design text follows. The three front-end prototypes (`frontend/design/concept_a4_pip.html`,
`clinician_console.html`, `audit_console.html`) show these APIs; "planned API" tags mark every part that
needs the new code below. Everything else on the screens maps to code that exists and is tested.

## 1. What the code already gives us (verified by reading it)

**Risk levels (Agent 4, `agents/agent4/risk/aggregate.py`, `risk_rules.yaml`)** — four levels, first match wins:

| Level | status | requires_human | urgency | Fixed template next action |
|---|---|---|---|---|
| HIGH | escalate | **true** | urgent | Contact your obstetrician or go to the hospital for assessment soon |
| MODERATE | success / needs_info | false | soon | Book a follow-up as advised and keep recording how your symptoms change |
| LOW | success | false | routine | Keep to the routine prenatal check-up schedule… |
| UNKNOWN | needs_info / error | false | routine | Provide the missing information and reassess |

The patient UI uses exactly these four levels and wordings (red flag = HIGH, amber flag = MODERATE).

**Human-in-the-loop pieces that exist**
* Orchestrator: HIGH -> Agent 5 `check_and_execute(external_escalation)` -> consent gate -> `Notifier.send()`.
* `Notifier` is a one-method Protocol; only `MockNotifier` is allowed (`NOTIFIER_BACKEND=mock`, fail-closed, no network).
  Its payload allow-list is deliberately tiny (`risk_level`, `rule_ids`, `timestamp`).
* DB `risk_status` already has the columns a hand-off needs: `escalation_status` (not_required/pending/escalated/
  acknowledged/resolved), `escalation_target` (`clinician` …), `human_review_required`,
  `human_review_status` (not_required/pending/in_review/completed/rejected), `human_reviewer_id`,
  `human_reviewed_at`, `human_review_notes`.
* `RiskRepository` has `escalate`, `acknowledge`, `resolve`, `request_human_review`, `count_pending_human_review`;
  `follow_up.human_review_pending_count` is already in the state API.
* **Missing:** nothing sets those columns during a real request, there is no clinician/reply endpoint, and the
  notifier payload cannot carry clinical facts.

**Audit (Agent 5, `agents/agent5/governance/audit_store.py`)**
* JSONL, append-only, hash-chained. `query(filters, limit)` filters: `request_id`, `agent`, `risk_level`, `action`,
  `since`, `until`. `stats()` -> total, by_agent, by_risk_level, by_action, `escalations`, `denied`.
  `verify_chain()` -> ok / broken_seq / problem. `/agent/run task=query_audit` already serves query + stats
  (its docstring: "the frontend audit-trail page ... goes through here"). **`verify_chain` is not exposed yet.**
* Events carry the standard 10 fields only; no `user_id`, no free text (by design, good for an auditor role).
* Gaps: Agent 2 audits to the DB table `audit_events` (not the JSONL); Agent 3 writes `consultation_history`
  only; so one request is split over three places (already on the open list).
* No authentication or roles anywhere in `main.py` (login was out of scope).

## 2. Hand-off interface (standard protocol: HL7 FHIR R4)

Why FHIR: it is the standard way to exchange clinical data, has ready resources for each thing we send, and can
be validated by any FHIR tool, without us inventing a format. We build a **Bundle (type `collection`)**:

| Our data | FHIR resource | Coding |
|---|---|---|
| user (pseudonym only) | `Patient` (`id` = salted hash of user_id, `gender` female) | no name, no contact |
| gestational week | `Observation` | LOINC 11884-4 (wk) |
| BP | `Observation` panel 85354-9 + components 8480-6 / 8462-4 | mm[Hg] |
| fasting glucose | `Observation` | LOINC 14771-0 (mmol/L) |
| hemoglobin / platelets | `Observation` | LOINC 718-7 / 777-3 |
| saved symptoms | `Condition` (`verificationStatus=unconfirmed`) | text only |
| Agent 4 result | `RiskAssessment` (`prediction.qualitativeRisk`, `note` = rule ids, method = rule table v1) | |
| the request to a clinician | `ServiceRequest` (`intent=proposal`, `priority` = urgent for HIGH) | |
| doctor reply | `Communication` (`inResponseTo` the request, `payload.contentString`) | |

Only **user-confirmed** reports/symptoms are included, each noted "patient-confirmed, not clinician-verified".
Units come from the key convention already used by extraction (`fasting_glucose` = mmol/L; `*_unit_unknown` /
`*_unit_unsupported` keys are sent as text with no unit, never as a number with a guessed unit).

Transport is a new Protocol next to `Notifier`: `ClinicianGateway.send_bundle(bundle) -> receipt`.
Only a `MockGateway` ships (stores the bundle, returns a receipt id). A real FHIR server is a config swap later,
like the notifier. Default stays "no network".

Endpoints (patient side needs no new auth model; clinician side is token-gated, section 4):

| Method + path | Who | Does |
|---|---|---|
| `POST /users/{id}/handoff` | patient | consent check via Agent 5 (`external_escalation`, audited) -> build bundle -> gateway -> set `escalation_status='escalated'`, `escalation_target='clinician'`, `human_review_status='pending'` on the current `risk_status` -> returns handoff id + what was shared |
| `GET /users/{id}/handoffs` | patient | status, shared items, **doctor reply** (`human_review_notes`, `human_reviewer_id`, `human_reviewed_at`) |
| `GET /clinician/handoffs?status=pending\|replied` | clinician | queue (pseudonymous ids, level, week, age of request) |
| `GET /clinician/handoffs/{id}` | clinician | summary view data |
| `GET /clinician/handoffs/{id}/fhir` | clinician | the Bundle JSON |
| `POST /clinician/handoffs/{id}/reply` `{reviewer_id, note}` | clinician | `human_review_status='completed'`, notes + reviewer + time; `escalation_status='acknowledged'`; writes an audit event |

Handoff id = `risk_status_id` (no new table). Limit: one short reply per hand-off (`human_review_notes`). If the
team wants a back-and-forth thread, add a small `handoff_messages` table; the API above does not change.
Replies are stored as a short note and shown as such. The UI must not present them as diagnosis or prescription.

Safety rules to keep: patient chooses to send (or the consent gate allows it); the chat-turn check still never
escalates on unconfirmed text; nothing real is sent unless someone deliberately swaps the gateway.

## 3. Audit console API (read-only, auditor role)

| Method + path | Backed by |
|---|---|
| `GET /audit/events?request_id&agent&risk_level&action&since&until&limit` | `AuditStore.query` |
| `GET /audit/stats?...same filters` | `AuditStore.stats` |
| `GET /audit/integrity` | `AuditStore.verify_chain` (new thin wrapper) |
| `GET /audit/requests/{request_id}` | JSONL events + DB `audit_events` (Agent 2) for that request, merged by time; consultation id from `consultation_history` |
| `GET /audit/consents` | JSONL `consent_check` events (decision allowed/denied) |

The console shows decisions and data-access **paths** only. No health content, no names, no user ids.
Every audit query writes its own `query_audit` event (already implemented in Agent 5).

## 4. Role separation

Three separate pages served by the same API: `/` patient, `/clinician`, `/audit` (static HTML).
Role gate = FastAPI dependency reading `Authorization: Bearer <token>`; tokens from env
(`CLINICIAN_TOKEN`, `AUDITOR_TOKEN`), compared in constant time, missing env => endpoints refuse (fail closed).
Honest limit: this is demo-grade role separation, not real authentication (no accounts, no expiry). State that in
the report; production would use OIDC and per-clinician identity.

## 5. Work plan and tests (about one focused batch)

1. `schemas/fhir_handoff.py`: bundle builder + unit tests (golden JSON; units; unconfirmed excluded; no name/contact).
2. `tools/clinician_gateway.py`: Protocol + `MockGateway` (+ static test: no network imports, like the notifier).
3. `repositories/risk_repo.py`: `record_handoff` / `record_clinician_reply` in one transaction each, state-machine checks,
   ownership checks (patient only sees own hand-offs). Real-DB tests (existing test DB).
4. `main.py`: endpoints above + role dependency; consent denial returns a clear 403 and is audited.
5. Audit endpoints + merged request trace; DB test for the merge.
6. Front end: wire the three pages to these endpoints.

## 6. Questions for the team
* One reply per hand-off, or a thread (new table)?
* Is it acceptable to show the clinician the pseudonymous id only, or does the course story need a name?
* Should a HIGH result auto-create the hand-off when consent is on, or should it always be the patient's tap?
  (Prototype: patient's tap, because the code today never sends clinical facts automatically.)
* Add Agent 3 consultation events to the audit trail so the auditor sees a full request?
