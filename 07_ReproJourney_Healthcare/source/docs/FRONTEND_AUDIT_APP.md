# Audit console (batch 4C) — the real front end for the auditor role

Built from `frontend/design/approved_v2/audit_console.html`. A **separate page and role**; read-only (it only sends GET
requests). Plain HTML/CSS/JS (ES modules, no build step, no third-party scripts).

## Open it
1. `.env` must contain `AUDITOR_TOKEN=<64 characters>` (different from the clinician token); start the API.
2. Open `http://audit.localhost:8000/` and paste **only the 64 characters** after `AUDITOR_TOKEN=` (a pasted
   `AUDITOR_TOKEN=` prefix is stripped). The token stays in this tab (`sessionStorage`), never in the URL or `localStorage`.

## Files (`frontend/audit/`)
`index.html`, `styles.css` (from the approved design), `app.css`, `js/api.js` (GET only, the one place that calls the
backend), `js/main.js`. Served by `main.py` at `/audit-app/` (own mount, only this folder).

## Screen → API
| Screen | Calls |
|---|---|
| Overview tiles, "By agent / risk level / action" bars | `GET /audit/stats` with the current filters (total, escalations, by_agent, by_risk_level, by_action) |
| Filters (request id, agent, risk level, action, since, needed a human, rows 50–500) → event table (newest first, "showing N of M") | `GET /audit/events` |
| Click an event → request trace | `GET /audit/requests/{request_id}`: events from the governance log and the database, each labelled with its store, proposals (status only), selected event's data-access **paths**, raw event JSON, `known_gaps` footnote |
| Consent checks tile + "Consent decisions" table | `GET /audit/consents` (all time) |
| "Verify hash chain" | `GET /audit/integrity` → "✓ Verified N records" or "✗ Chain broken at record N · problem" |

## Behaviour that matters
* Shows decisions and paths only: no health values, user ids, session ids or names (the API never returns them).
* **Every read is itself written to the audit log** (`query_audit`, `verify_audit_chain`). So the page reads on demand
  (Apply / Refresh / row click) and does not poll; one refresh = 3 audit events (stats, events, consents).
* "Needed a human" narrows the table only (the API has no such filter for stats); the page says so under the filters.
* The action list is filled from what the log actually contains.
* 401/403/503 sign you out with the reason (wrong token, clinician token used here, role not configured);
  a refused audit write (503 `audit_unavailable`) is explained; network errors show a retry banner.
* Simulated notifications are labelled "simulated"; nothing real is contacted.

## Verified (real run: Docker DB, real audit log with 140+ events, a real chat consult + automatic hand-off, throw-away token)
Wrong token (with a pasted prefix) → friendly error; right token → totals, per-agent bars including `consultant`,
action list from the log, consent counts; filter by request id → the 5 events of that request; opening
`consult_answer` shows risk + consultant + governance steps, guideline document names, data-access paths (no question
text), store labels and the gap note; "Verify hash chain" → ✓ 147 records; "needed a human" and "last hour" filters
correct; Reset works; token never in the page HTML; no console errors apart from the intended 403.
Test user deleted afterwards. Not verified: real phones, other browsers, a tampered log in the browser (the backend test
covers tamper detection).
