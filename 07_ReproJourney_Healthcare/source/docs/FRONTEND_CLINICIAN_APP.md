# Clinician console (batch 4B) — the real front end for the doctor side

Built from `frontend/design/approved_v2/clinician_console.html`. A **separate page and role** from the patient app.
Plain HTML/CSS/JS (ES modules, no build step, no third-party scripts).

## Open it
1. Put `CLINICIAN_TOKEN=<64 characters>` in `.env` (see `docs/API_HANDOFF_AUDIT.md`) and start the API
   (`python -m uvicorn main:app --port 8000`).
2. Open `http://clinician.localhost:8000/` (its own address; the patient and audit pages are not served there).
3. Sign in: paste **only the 64 characters** after `CLINICIAN_TOKEN=` (a pasted `CLINICIAN_TOKEN=` prefix is stripped
   for you) and type the name that should appear with your reply. The token is kept in this tab (`sessionStorage`),
   never in the URL or `localStorage`, and is cleared on sign-out or when the tab closes.
To see something in the queue, run a patient flow first (patient app: sample report → save; with consent ON the
hand-off is created automatically). `scripts/new_demo_user.py` makes a fresh consenting user.

## Files (`frontend/clinician/`)
| File | Role |
|---|---|
| `index.html`, `styles.css` (from the approved design), `app.css` | page and look |
| `js/api.js` | the only place that calls the backend; sends `Authorization: Bearer <token>` |
| `js/rules.js` | plain descriptions of rule ids copied from `risk_rules.yaml` (a test checks the ids exist there) |
| `js/main.js` | sign-in, queue, case view, FHIR tab, reply, conflict handling, 30 s refresh |
Served by `main.py` at `/clinician-app/` (its own mount; serves only this folder).

## Screen → API
| Screen / action | Calls |
|---|---|
| Queue (Waiting / Replied counts, filter, refresh every 30 s) | `GET /clinician/handoffs?limit=200` (pseudonymous id, level, week, rule ids, age, trigger) |
| Case → Summary (why flagged, shared observations with units, saved symptoms, note) | `GET /clinician/handoffs/{id}` |
| Case → FHIR bundle (copy JSON) | `GET /clinician/handoffs/{id}/fhir` |
| Send reply (one short note, ≤ 1000 characters, templates available) | `POST /clinician/handoffs/{id}/reply` `{reviewer_id, note}` |

## Behaviour that matters
* Pseudonym only; no real user id, no name or contact is ever shown (the bundle has none).
* Values are labelled "patient-confirmed, not clinician-verified"; a value without a known unit shows "not stated".
* Auto-shared vs patient-sent is shown on every case (`trigger`).
* One reply per hand-off: if someone replied first (409), the page shows the existing reply and does not overwrite it.
* 401/403/503 sign you out with the reason (wrong token, role not configured); network errors show a retry banner.
* Replies are short notes; the patient sees them labelled "not a diagnosis or prescription".

## Verified (real run: Docker DB, real Agents 2–5, two real automatic hand-offs, throw-away test token)
Wrong token (with a pasted `CLINICIAN_TOKEN=` prefix) → friendly error; right token → queue of 2 with counts; summary
shows rule id, observations with units and "patient-confirmed"; FHIR tab shows the bundle with no real user id; reply
sent → case moves to Replied and counts update; a competing reply made through the API first → the page shows that reply
instead of overwriting; token never appears in the page HTML; no console errors apart from the intended 403.
Test data was deleted afterwards. Not verified: real phones, other browsers.
