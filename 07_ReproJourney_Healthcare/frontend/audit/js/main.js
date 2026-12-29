// ReproJourney audit console (auditor role, read-only). Shows decisions and data-access paths, never health content.
import { api, token, ApiError } from './api.js';

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (iso) => new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' });
const levelPill = (l) => `<span class="pill ${l === 'HIGH' ? 'crit' : l === 'MODERATE' ? 'warn' : l === 'LOW' ? 'ok' : ''}">${esc(l)}</span>`;

let events = [];
let selectedKey = null;
let knownActions = new Set();

// ---- errors / sign in ----
function showError(e) {
  if (e instanceof ApiError && [401, 403, 503].includes(e.status)) {
    signOut(e.status === 503 ? 'Auditor access is not set up on the server (no AUDITOR_TOKEN).' : e.status === 403 ? 'That token is not valid for the auditor role.' : 'Please sign in.');
    return;
  }
  const box = $('#err'); box.hidden = false;
  const msg = e.code === 'audit_unavailable' ? 'The audit log could not record this query, so it was refused (audit comes first).' : (e.message || 'Something went wrong.');
  box.innerHTML = `<span>${esc(msg)}</span><button id="retry">Try again</button>`;
  $('#retry').onclick = () => { box.hidden = true; load(); };
}
const clearError = () => { $('#err').hidden = true; };
function showLogin(msg = '') { $('#login').hidden = false; $('#main').hidden = true; $('#signout').hidden = true; $('#loginErr').textContent = msg; }
function signOut(msg = '') { token.clear(); events = []; selectedKey = null; showLogin(msg); }
$('#loginForm').onsubmit = async (ev) => {
  ev.preventDefault();
  const t = $('#tok').value.trim().replace(/^.*=/, ''); if (!t) return;
  token.set(t); $('#tok').value = ''; $('#loginErr').textContent = 'Checking…';
  try { await api.stats({}); $('#login').hidden = true; start(); }
  catch (e) { token.clear(); $('#loginErr').textContent = e.status === 403 || e.status === 401 ? 'That token is not valid for the auditor role. Paste only the 64 characters after AUDITOR_TOKEN= (not the clinician token).' : e.status === 503 ? 'Auditor access is not set up on the server (no AUDITOR_TOKEN in .env).' : e.message; }
};
$('#signout').onclick = () => signOut('Signed out.');

// ---- filters ----
function filters() {
  const since = $('#fSince').value;
  return {
    request_id: $('#fReq').value.trim(), agent: $('#fAgent').value, risk_level: $('#fLvl').value, action: $('#fAct').value,
    since: since ? new Date(Date.now() - Number(since) * 3600000).toISOString() : '',
  };
}

// ---- load everything for the current filters ----
async function load() {
  const f = filters(), human = $('#fHum').value, limit = $('#fLimit').value;
  $('#humNote').hidden = !human;
  try {
    const [stats, list, cons] = await Promise.all([api.stats(f), api.events({ ...f, human_required: human, limit }), api.consents()]);
    clearError();
    drawStats(stats); drawEvents(list); drawConsents(cons);
    stats && Object.keys(stats.by_action || {}).forEach((a) => knownActions.add(a));
    syncActionSelect();
  } catch (e) { showError(e); }
}
function syncActionSelect() {
  const sel = $('#fAct'), cur = sel.value;
  sel.innerHTML = '<option value="">All</option>' + [...knownActions].sort().map((a) => `<option>${esc(a)}</option>`).join('');
  sel.value = cur;
}
function bars(box, counts, level) {
  const entries = Object.entries(counts || {}).sort((a, b) => b[1] - a[1]), max = Math.max(1, ...entries.map(([, v]) => v));
  box.innerHTML = entries.length ? entries.map(([k, v]) => `<div class="bar ${level ? esc(k) : ''}"><span>${esc(k)}</span><span class="t"><i style="width:${(v / max) * 100}%"></i></span><span>${v}</span></div>`).join('') : '<div class="empty">No events.</div>';
}
function drawStats(s) {
  $('#kTotal').textContent = s.total; $('#kEsc').textContent = s.escalations;
  bars($('#cAgent'), s.by_agent); bars($('#cLvl'), s.by_risk_level, true); bars($('#cAct'), s.by_action);
}

// ---- events table ----
const keyOf = (e) => `${e.timestamp}|${e.request_id}|${e.agent}|${e.action}`;
function drawEvents(res) {
  events = res.events;
  $('#cnt').textContent = `(showing ${res.returned} of ${res.matched})`;
  const body = $('#rows'); body.innerHTML = '';
  if (!events.length) { body.innerHTML = '<tr><td colspan="7" class="empty" style="padding:16px">No events match these filters.</td></tr>'; return; }
  for (const e of events) {
    const tr = document.createElement('tr');
    tr.className = 'row'; tr.tabIndex = 0; tr.setAttribute('aria-selected', String(keyOf(e) === selectedKey));
    tr.innerHTML = `<td class="m">${esc(fmt(e.timestamp))}</td><td class="m">${esc(e.request_id)}</td><td>${esc(e.agent)}</td><td>${esc(e.action)}</td><td>${esc(e.decision)}${e.action === 'mock_notify' ? ' <span class="pill sim">simulated</span>' : ''}</td><td>${levelPill(e.risk_level)}</td><td>${e.human_required ? '<span class="pill crit">human</span>' : ''}</td>`;
    const open = () => { selectedKey = keyOf(e); document.querySelectorAll('#rows tr').forEach((r) => r.setAttribute('aria-selected', 'false')); tr.setAttribute('aria-selected', 'true'); showTrace(e); };
    tr.onclick = open; tr.onkeydown = (ev) => { if (ev.key === 'Enter') open(); };
    body.append(tr);
  }
}

// ---- request trace ----
async function showTrace(e) {
  const box = $('#trace'); box.innerHTML = '<div class="empty">Loading…</div>';
  let t;
  try { t = await api.trace(e.request_id); } catch (err) { showError(err); return; }
  const raw = { timestamp: e.timestamp, request_id: e.request_id, agent: e.agent, action: e.action, data_accessed: `${e.data_accessed.length} paths (listed above)`, tool_used: e.tool_used, source: e.source, decision: e.decision, risk_level: e.risk_level, human_required: e.human_required };
  box.innerHTML = `<div class="path">${esc(t.request_id)}</div>
    <ul class="tl">${t.events.map((x) => `<li><b>${esc(x.agent)} · ${esc(x.action)}</b><div>${esc(x.decision)}</div><div class="eyebrow">${esc(fmt(x.timestamp))} · ${esc(x.source_store === 'database' ? 'database' : 'governance log')} · risk ${esc(x.risk_level)}${x.human_required ? ' · human required' : ''}</div>${x.source && x.source.length ? `<div class="path">sources: ${esc(x.source.join(' · '))}</div>` : ''}</li>`).join('') || '<li class="empty">No events found for this request.</li>'}</ul>
    <div class="eyebrow" style="margin-top:12px">Proposals in this request (status only)</div>${t.proposals.length ? t.proposals.map((p) => `<div class="path">${esc(p.target_table)} · ${esc(p.operation_type)} · ${esc(p.status)}${p.change_category ? ` · ${esc(p.change_category)}` : ''}</div>`).join('') : '<div class="empty">None.</div>'}
    <div class="eyebrow" style="margin-top:12px">Selected event · data accessed (paths only)</div>${e.data_accessed.length ? e.data_accessed.map((p) => `<div class="path">${esc(p)}</div>`).join('') : '<div class="empty">None.</div>'}
    <div class="eyebrow" style="margin-top:12px">Raw event</div><pre>${esc(JSON.stringify(raw, null, 2))}</pre>
    <div class="eyebrow" style="margin-top:12px">Sources of this trace</div><div class="path">governance log: ${t.sources.governance_log} · database: ${t.sources.database}</div>
    ${t.known_gaps.map((g) => `<div class="path" style="margin-top:6px">Note: ${esc(g)}</div>`).join('')}`;
}

// ---- consents ----
function drawConsents(c) {
  const n = c.counts.allowed + c.counts.denied + c.counts.pending;
  $('#kCons').textContent = n;
  $('#kConsSub').textContent = `${c.counts.allowed} allowed · ${c.counts.denied} denied · ${c.counts.pending} not asked`;
  $('#consRows').innerHTML = c.events.slice(0, 15).map((e) => `<tr><td class="m">${esc(fmt(e.timestamp))}</td><td class="m">${esc(e.request_id)}</td><td><span class="pill ${e.result === 'allowed' ? 'ok' : e.result === 'denied' ? 'crit' : 'warn'}">${esc(e.result || '?')}</span></td><td>${esc(e.decision)}</td></tr>`).join('') || '<tr><td colspan="4" class="empty" style="padding:16px">No consent checks yet.</td></tr>';
}

// ---- integrity ----
$('#verify').onclick = async () => {
  const k = $('#kChain'); k.textContent = 'Checking…';
  try {
    const r = await api.integrity();
    k.innerHTML = r.ok ? `<span class="ok-text">✓ Verified</span> <span class="pill ok">${r.records_checked} records · no gaps</span>` : `<span class="bad-text">✗ Chain broken</span> <span class="pill crit">at record ${esc(r.broken_seq)} · ${esc(r.problem)}</span>`;
    if (r.skipped_lines && r.skipped_lines.length) k.innerHTML += ` <span class="pill warn">${r.skipped_lines.length} unreadable line(s) skipped</span>`;
  } catch (e) { k.textContent = 'Not verified'; showError(e); }
};

// ---- wiring ----
$('#f').onsubmit = (e) => { e.preventDefault(); selectedKey = null; load(); };
$('#f').addEventListener('reset', () => setTimeout(() => { selectedKey = null; load(); }));
$('#refreshBtn').onclick = () => load();
$('#theme').onclick = () => { const r = document.documentElement; const d = r.dataset.theme ? r.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme:dark)').matches; r.dataset.theme = d ? 'light' : 'dark'; };
function start() { $('#main').hidden = false; $('#signout').hidden = false; load(); }
if (token.get()) start(); else showLogin();
