// ReproJourney clinician console. Shows only what the patient's hand-off contains; replies are one short note.
import { api, token, ApiError } from './api.js';
import { describeRule } from './rules.js';

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const flag = (c) => `<svg class="flag" viewBox="0 0 26 26" aria-hidden="true"><path d="M6 3v21" stroke="${c}" stroke-width="2.6" stroke-linecap="round"/><path d="M7 4h14l-4 5 4 5H7z" fill="${c}"/></svg>`;
const MAX_NOTE = 1000;
const TEMPLATES = ['Please come in to the clinic today so we can recheck.', 'Please go to the emergency department now.', 'Keep monitoring and recheck within 24 hours.'];

let all = [];           // queue items (every status)
let filter = 'pending';
let current = null;     // selected handoff_id
let detail = null;      // detail of the selected one
let tab = 'sum';
let fhirCache = {};
const drafts = {};      // unsent reply text per hand-off, kept while switching cases or tabs
let reviewer = (() => { try { return sessionStorage.getItem('rj_clinician_name') || ''; } catch { return ''; } })();

// ---- time ----
const ago = (iso) => { const m = Math.max(0, Math.round((Date.now() - new Date(iso)) / 60000)); return m < 1 ? 'just now' : m < 60 ? `${m} min ago` : m < 1440 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} d ago`; };
const when = (iso) => new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
const levelColor = (l) => (l === 'HIGH' ? 'var(--crit)' : 'var(--warn)');

// ---- errors ----
function showError(e) {
  if (e instanceof ApiError && [401, 403, 503].includes(e.status)) {
    const msg = e.status === 503 ? 'Clinician access is not set up on the server (no CLINICIAN_TOKEN).' : e.status === 403 ? 'That token is not valid for the clinician role.' : 'Please sign in.';
    signOut(msg); return;
  }
  const box = $('#err'); box.hidden = false;
  box.innerHTML = `<span>${esc(e.message || 'Something went wrong.')}</span><button id="retry">Try again</button>`;
  $('#retry').onclick = () => { box.hidden = true; loadQueue(); };
}
const clearError = () => { $('#err').hidden = true; };

// ---- sign in / out ----
function showLogin(msg = '') {
  $('#login').hidden = false; $('#main').hidden = true; $('#signout').hidden = true; $('#who').hidden = true;
  $('#loginErr').textContent = msg; $('#rid').value = reviewer;
}
function signOut(msg = '') { token.clear(); all = []; detail = null; current = null; fhirCache = {}; showLogin(msg); }
$('#loginForm').onsubmit = async (ev) => {
  ev.preventDefault();
  const t = $('#tok').value.trim().replace(/^.*=/, ''), name = $('#rid').value.trim();
  if (!t || !name) return;
  token.set(t); reviewer = name; try { sessionStorage.setItem('rj_clinician_name', name); } catch { /* ignore */ }
  $('#tok').value = ''; $('#loginErr').textContent = 'Checking…';
  try { await api.queue(); $('#login').hidden = true; start(); }
  catch (e) { token.clear(); $('#loginErr').textContent = e.status === 403 || e.status === 401 ? 'That token is not valid for the clinician role. Paste only the 64 characters after CLINICIAN_TOKEN=.' : e.status === 503 ? 'Clinician access is not set up on the server (no CLINICIAN_TOKEN in .env).' : e.message; }
};
$('#signout').onclick = () => signOut('Signed out.');

// ---- queue ----
async function loadQueue() {
  try { all = (await api.queue()).handoffs; clearError(); }
  catch (e) { showError(e); return; }
  if (!all.find((h) => h.handoff_id === current)) { const first = all.find((h) => h.status === filter); current = first ? first.handoff_id : null; detail = null; }
  drawQueue();
  if (current && (!detail || detail.handoff_id !== current)) await loadDetail(current);
  else if (!isTyping()) drawCase();   // the 30 s refresh must never wipe a reply being written
}
/** True while the reply box is focused or holds text: redrawing the case would clear it. */
function isTyping() { const ta = $('#ta'); return !!ta && (document.activeElement === ta || ta.value.length > 0); }
function drawQueue() {
  $('#nP').textContent = all.filter((h) => h.status === 'pending').length;
  $('#nR').textContent = all.filter((h) => h.status === 'replied').length;
  document.querySelectorAll('.qh [data-f]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.f === filter)));
  const list = all.filter((h) => h.status === filter), box = $('#queue'); box.innerHTML = '';
  if (!list.length) { box.innerHTML = `<div class="queue-empty">${filter === 'pending' ? 'No hand-offs are waiting.' : 'No replies yet.'}</div>`; return; }
  for (const h of list) {
    const b = document.createElement('button');
    b.className = `case ${h.risk_level}`; b.setAttribute('aria-current', String(h.handoff_id === current));
    b.innerHTML = `<span style="display:flex;justify-content:space-between;gap:8px"><b>${esc(h.patient)}</b><span class="pill ${h.risk_level === 'HIGH' ? 'crit' : 'warn'}">${flag(levelColor(h.risk_level))} ${esc(h.risk_level)}</span></span><span>${esc(h.rule_ids.map((r) => describeRule(r).text.split(' (')[0]).slice(0, 1).join('') || 'Flagged by the rule table')}</span><span class="mono" style="font-size:11.5px;color:var(--muted)">week ${esc(h.gestational_week ?? '?')} · received ${esc(ago(h.sent_at))} · ${h.trigger === 'auto' ? 'shared automatically' : 'sent by patient'}</span>`;
    b.onclick = () => { current = h.handoff_id; tab = 'sum'; drawQueue(); loadDetail(h.handoff_id); };
    box.append(b);
  }
}
document.querySelectorAll('.qh [data-f]').forEach((b) => (b.onclick = () => { filter = b.dataset.f; const first = all.find((h) => h.status === filter); current = first ? first.handoff_id : null; detail = null; drawQueue(); if (current) loadDetail(current); else drawCase(); }));
$('#refresh').onclick = () => loadQueue();

// ---- case ----
async function loadDetail(id) {
  $('#case').innerHTML = '<div class="body empty">Loading…</div>';
  try { detail = await api.detail(id); clearError(); } catch (e) { showError(e); return; }
  drawCase();
}
function reasonsHtml(d) {
  const ids = d.summary.rule_ids.length ? d.summary.rule_ids : d.rule_ids;
  if (!ids.length) return '<div class="empty">No rule ids were listed.</div>';
  return ids.map((id) => { const r = describeRule(id); return `<div class="reason ${r.level === 'MODERATE' ? 'm' : ''}"><code>${esc(id)}</code><span>${esc(r.text)}</span><em>${esc(r.level || '')}</em></div>`; }).join('');
}
function replyHtml(d) {
  if (d.status === 'replied' && d.reply) return `<div class="sent"><b>Reply sent to the patient</b><div>${esc(d.reply.note)}</div><div class="mono" style="font-size:11.5px;color:var(--muted)">${esc(d.reply.reviewer_id)} · ${esc(when(d.reply.replied_at))}</div></div>`;
  return `<div><div class="eyebrow" style="margin-bottom:6px">Your reply</div>
    <textarea id="ta" maxlength="${MAX_NOTE}" aria-label="Reply to the patient" placeholder="A short note the patient will see, for example when to come in.">${esc(drafts[d.handoff_id] || '')}</textarea>
    <div class="counter"><span id="cnt">${(drafts[d.handoff_id] || '').length}</span> / ${MAX_NOTE}</div>
    <div class="tpl" style="margin:8px 0">${TEMPLATES.map((t) => `<button type="button">${esc(t)}</button>`).join('')}</div>
    <div class="row-actions"><button class="tbtn pri" id="send">Send reply</button><span style="color:var(--muted);font-size:12.5px">One short reply per hand-off. Replying as <b>${esc(reviewer)}</b>. Not a diagnosis or prescription.</span></div>
    <div class="err" id="replyErr" role="alert"></div></div>`;
}
function drawCase() {
  const box = $('#case');
  if (!detail) { box.innerHTML = '<div class="body empty">Select a case.</div>'; return; }
  const d = detail, s = d.summary;
  const sum = `<div class="body">
    <div class="note">🛈 <div>${esc(d.note)}</div></div>
    <div><div class="eyebrow" style="margin-bottom:6px">Why it was flagged</div>${reasonsHtml(d)}</div>
    <div><div class="eyebrow" style="margin-bottom:6px">Shared observations</div>${s.observations.length ? `<div class="scrollx"><table><thead><tr><th>Indicator</th><th>Value</th><th>Unit</th><th>Report date</th></tr></thead><tbody>${s.observations.map((o) => `<tr><td>${esc(o.indicator)}</td><td class="v">${esc(o.value)}</td><td class="v">${o.unit ? esc(o.unit) : '<span class="empty">not stated</span>'}</td><td>${esc(o.date || '')}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">No observations were shared.</div>'}</div>
    <div><div class="eyebrow" style="margin-bottom:6px">Symptoms the patient saved</div>${s.symptoms.length ? `<table><tbody>${s.symptoms.map((c) => `<tr><td>${esc(String(c.symptom).replace(/_/g, ' '))}</td><td>${esc(c.severity || 'severity not stated')}</td><td><span class="pill sky">patient-confirmed</span></td></tr>`).join('')}</tbody></table>${[...new Set(s.symptoms.map((c) => c.words).filter(Boolean))].map((w) => `<div class="note" style="margin-top:8px"><div><div class="eyebrow">The patient’s own words</div><div style="white-space:pre-wrap">${esc(w)}</div></div></div>`).join('')}` : '<div class="empty">None shared.</div>'}</div>
    ${replyHtml(d)}</div>`;
  const fh = `<div class="body"><div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><span class="pill sky">HL7 FHIR R4 · Bundle (collection)</span><span class="mono" style="color:var(--muted);font-size:12px">GET ${esc(d.fhir_path)}</span><span class="sp"></span><button class="tbtn" id="cp">Copy JSON</button></div><pre id="js">Loading…</pre></div>`;
  box.innerHTML = `<div class="head"><span class="lvl ${esc(d.risk_level)}">${flag('#fff')} ${esc(d.risk_level)}</span><h2>${esc(d.patient)} · week ${esc(d.gestational_week ?? '?')}</h2><span class="pill ${d.status === 'replied' ? 'ok' : 'warn'}">${d.status === 'replied' ? 'replied' : 'waiting for reply'}</span><span class="pill sky">${d.trigger === 'auto' ? 'Shared automatically (patient allowed)' : 'Sent by the patient'}</span><span class="sp"></span><span class="mono" style="color:var(--muted);font-size:12px">${esc(d.handoff_id.slice(0, 8))} · received ${esc(when(d.sent_at))}</span></div>
    <div class="tabs" role="tablist"><button role="tab" data-t="sum" aria-selected="${tab === 'sum'}">Summary</button><button role="tab" data-t="fhir" aria-selected="${tab === 'fhir'}">FHIR bundle</button></div>${tab === 'sum' ? sum : fh}`;
  box.querySelectorAll('[data-t]').forEach((b) => (b.onclick = () => { tab = b.dataset.t; drawCase(); }));
  if (tab === 'fhir') loadFhir(d.handoff_id);
  const ta = $('#ta'); if (ta) wireReply(ta, d);
}
async function loadFhir(id) {
  const pre = $('#js'); if (!pre) return;
  try { fhirCache[id] = fhirCache[id] || JSON.stringify(await api.fhir(id), null, 2); pre.textContent = fhirCache[id]; } catch (e) { showError(e); return; }
  const cp = $('#cp');
  cp.onclick = async () => { try { await navigator.clipboard.writeText(fhirCache[id]); cp.textContent = 'Copied'; } catch { const r = document.createRange(); r.selectNodeContents(pre); getSelection().removeAllRanges(); getSelection().addRange(r); cp.textContent = 'Selected: press Ctrl+C'; } };
}
function wireReply(ta, d) {
  ta.oninput = () => { $('#cnt').textContent = ta.value.length; drafts[d.handoff_id] = ta.value; };
  document.querySelectorAll('.tpl button').forEach((b) => (b.onclick = () => { ta.value = b.textContent; ta.oninput(); ta.focus(); }));
  $('#send').onclick = async () => {
    const note = ta.value.trim(), err = $('#replyErr'); err.textContent = '';
    if (!note) { err.textContent = 'Write a short note first.'; ta.focus(); return; }
    $('#send').disabled = true;
    try { detail = await api.reply(d.handoff_id, reviewer, note); filter = 'replied'; await loadQueue(); }
    catch (e) {
      if (e.status === 409) { err.textContent = 'This hand-off already has a reply. Showing it now.'; await loadQueue(); await loadDetail(d.handoff_id); return; }
      if ([401, 403, 503].includes(e.status)) { showError(e); return; }
      err.textContent = e.message; $('#send').disabled = false;
    }
  };
}

// ---- start ----
let timer = null;
function start() {
  $('#main').hidden = false; $('#signout').hidden = false; $('#who').hidden = false; $('#who').textContent = `Signed in as ${reviewer}`;
  loadQueue();
  clearInterval(timer); timer = setInterval(() => { if (!document.hidden && token.get()) loadQueue(); }, 30000);
}
$('#theme').onclick = () => { const r = document.documentElement; const d = r.dataset.theme ? r.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme:dark)').matches; r.dataset.theme = d ? 'light' : 'dark'; };
if (token.get() && reviewer) start(); else showLogin();
