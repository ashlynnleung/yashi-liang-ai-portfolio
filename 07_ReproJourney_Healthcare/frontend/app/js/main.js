// ReproJourney patient app. Talks to the real backend only; every screen shows what the API returned.
import { api, ApiError } from './api.js';
import * as F from './format.js';
import { pip, flag, art } from './pip.js';

const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const el = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const esc = F.esc;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const store = { get: (k) => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* private mode */ } } };

// ---- who is this, and which conversation ----
// The signed-in patient comes from the login cookie (GET /auth/me), never from the address. Not signed in -> back to the welcome page.
const WELCOME = '/portal/';
const WHO = await fetch('/auth/me').then((r) => (r.ok ? r.json() : null)).catch(() => null);
if (!WHO) { location.replace(WELCOME); await new Promise(() => {}); }
const USER = WHO.user_id;
// the conversation id belongs to this patient: another account in the same browser gets its own, never the previous one's
const SESSION_KEY = `rj_session_${USER}`;
let SESSION = store.get(SESSION_KEY);
if (!SESSION) { SESSION = crypto.randomUUID(); store.set(SESSION_KEY, SESSION); }

let S = null;          // GET /users/{id}/state
let RISK_DUE = false;   // GET /users/{id}/risk/status: a record changed since the last risk check
let HO = [];           // GET /users/{id}/handoffs
let PENDING = [];      // GET /pending/{id}
const ANN_KEY = `rj_ann_${USER}`;
const announced = new Set((() => { try { const v = JSON.parse(localStorage.getItem(ANN_KEY) || '[]'); return Array.isArray(v) ? v : []; } catch { return []; } })());   // doctor replies already shown in the chat
const markAnnounced = (id) => { announced.add(id); try { localStorage.setItem(ANN_KEY, JSON.stringify([...announced].slice(-50))); } catch { /* private mode */ } };
let busy = false;

// =====================================================================================================
// Loading
// =====================================================================================================
async function refresh() {
  try {
    const [state, pending, handoffs, rs] = await Promise.all([api.state(USER), api.pending(USER).catch(() => ({ pending: [] })), api.handoffs(USER).catch(() => ({ handoffs: [] })), api.riskStatus(USER).catch(() => null)]);
    S = state; PENDING = pending.pending || []; HO = handoffs.handoffs || []; RISK_DUE = !!(rs && rs.check_due);
    $('#loadErr').hidden = true;
  } catch (e) {
    const msg = e.status === 404 ? 'I could not find your profile. Please log in again.' : e.status === 503 ? 'Your records could not be read right now. Nothing is shown as "no records" until they can be.' : F.errorText(e);
    const box = $('#loadErr'); box.hidden = false; box.innerHTML = `<span>${esc(msg)}</span><button id="retry">Try again</button>`; $('#retry').onclick = () => refresh();
    return false;
  }
  render();
  return true;
}

// =====================================================================================================
// Rendering of the data panels
// =====================================================================================================
function confirmedReports() { return (S?.reports || []).filter((r) => ['confirmed', 'edited'].includes(r.user_confirmation_status)); }
function level() { return S?.risk_status?.level || 'UNKNOWN'; }

function render() {
  if (!S) return;
  $('#userChip').textContent = S.profile.display_name || 'You';
  renderRisk(); renderRing(); renderHandoffState(); renderPending(); renderCharts(); renderTimeline(); renderValues(); renderProfile();
  $('#staleBar').hidden = !RISK_DUE;
  if (RECORDS) loadRecords();
}

function renderRisk() {
  const lv = level(), R = F.riskOf(lv), shown = lv === 'HIGH' || lv === 'MODERATE';
  const st = $('#strip'); st.className = shown ? 'strip on' : 'strip'; st.dataset.l = lv;
  $('#stripFlag').innerHTML = flag(R.color); $('#stripLead').textContent = `${R.tag[0]}${R.tag.slice(1).toLowerCase()} risk · ${R.lead}`; $('#stripAct').textContent = R.act;
  $('#status').dataset.l = lv; $('#pipStatus').innerHTML = pip(lv === 'HIGH' ? 'care' : 'happy');
  $('#rkTag').className = `rk ${lv}`; $('#rkTag').textContent = lv === 'UNKNOWN' ? 'NOT ENOUGH INFO' : `${R.tag} RISK`;
  $('#stT').textContent = R.lead; $('#stT').style.color = lv === 'HIGH' ? 'var(--care-ink)' : ''; $('#stS').textContent = R.act;
}

function renderRing() {
  const w = S.pregnancy?.gestational_week, due = S.pregnancy?.estimated_due_date;
  const frac = w == null ? 0 : Math.min(1, w / 40);
  $('#ringSvg').innerHTML = `<circle cx="75" cy="75" r="62" fill="none" stroke="color-mix(in srgb,var(--surface) 70%,transparent)" stroke-width="13"/><circle cx="75" cy="75" r="62" fill="none" stroke="#FF9F86" stroke-width="13" stroke-linecap="round" stroke-dasharray="${(389.6 * frac).toFixed(1)} 389.6" transform="rotate(-90 75 75)"/><g transform="translate(75 82)"><path d="M0 18c-22-14-22-34-9-34 6 0 9 4 9 8 0-4 3-8 9-8 13 0 13 20-9 34z" fill="var(--pink)" stroke="#E5708F" stroke-width="2.4" stroke-linejoin="round"/></g><text x="75" y="52" text-anchor="middle" font-weight="600" font-size="12" fill="var(--sky-ink)">${w == null ? 'WEEK ?' : `WEEK ${w}`}</text>`;
  $('#ringSvg').setAttribute('aria-label', w == null ? 'Pregnancy week not recorded' : `Week ${w} of 40`);
  $('#dueText').textContent = due ? `Due ${F.fmtDate(due)}` : 'Due date not recorded';
}

function latestHandoff() { return HO[0] || null; }
/** A doctor's reply: who, when, the short note. `foot` is already-escaped HTML for the line underneath. */
function replyCard(reply, foot = '') {
  return `<div class="doc"><div class="who"><span class="av">Dr</span><div>${esc(reply.reviewer_id)}<div class="meta">${esc(F.fmtDateTime(reply.replied_at))}</div></div></div><div>${esc(reply.note)}</div>${foot ? `<div class="meta">${foot}</div>` : ''}</div>`;
}
function renderHandoffState() {
  const h = latestHandoff(), box = $('#hoState');
  const asked = !!S.consent?.consent_given_at, on = asked && !!S.consent?.allow_external_escalation;
  const elevated = ['HIGH', 'MODERATE'].includes(level());
  const askBtn = elevated && !waitingForDoctor() ? '<div style="margin-top:8px"><button class="btn sm care" data-ask>Ask a doctor to look at this</button></div>' : '';
  if (!h) {
    const sharing = on ? 'Nothing shared yet. If your risk check shows Moderate or High risk, I’ll offer to send a short summary to a doctor, and only send it if you say yes.'
      : asked ? 'Nothing shared. Sharing with a doctor is switched off; you can change this in My profile.'
        : 'Nothing shared. I haven’t asked yet whether I may share a summary with a doctor; I’ll ask when it matters, or you can choose in My profile.';
    box.innerHTML = `${sharing}${askBtn}`; return;
  }
  if (h.status === 'replied' && h.reply) {
    box.innerHTML = `${replyCard(h.reply, esc(h.reply.label))}${askBtn}`;
  } else {
    box.innerHTML = `<b style="color:var(--ink)">Summary sent.</b> Waiting for a doctor to reply. I’ll show it here.`;
  }
}

function renderPending() {
  const n = S.follow_up?.pending_updates_count ?? PENDING.length;
  const box = $('#pending');
  if (!PENDING.length) { box.textContent = n ? `${n} change(s) are waiting for your OK.` : 'Nothing waiting.'; return; }
  box.innerHTML = PENDING.map((p) => { const d = F.describeProposal({ ...p, new_value: p.new_value }); return `<div class="pending-item"><b>${esc(d.title === 'a report' ? 'A report' : d.title === 'a symptom' ? 'A symptom' : 'A change')}</b><span class="meta">${esc(d.rows.map((r) => `${r.label}: ${r.value}`).slice(0, 3).join(' · '))}</span></div>`; }).join('') + '<div class="meta" style="margin-top:6px">Open the chat to confirm or reject.</div>';
}

// ---- blood pressure chart (marks, ticks and labels share one scale) ----
function bpPoints() {
  const due = S.pregnancy?.estimated_due_date, pts = [];
  for (const r of confirmedReports()) {
    const d = r.extracted_data || {};
    if (typeof d.systolic_bp !== 'number' || typeof d.diastolic_bp !== 'number') continue;
    const w = r.gestational_week_at_report ?? F.weekAt(r.report_date, due);
    pts.push({ w, date: r.report_date, s: d.systolic_bp, d: d.diastolic_bp });
  }
  // oldest first: by report date, then by the order they were saved
  return pts.sort((a, b) => String(a.date).localeCompare(String(b.date)));
}
/** One reading = one vertical bar from the bottom number to the top number; several readings are joined by a line. */
function drawSpark(sel) {
  const pts = bpPoints(), svg = $(sel);
  if (!pts.length) { svg.innerHTML = '<text x="165" y="80" text-anchor="middle" font-size="12" fill="var(--muted)" font-family="Nunito, sans-serif">No blood pressure from saved reports yet</text>'; return; }
  const W = 330, H = 170, L = 30, R = 8, T = 36, B = 24;
  const yMax = Math.max(180, Math.ceil(Math.max(...pts.map((p) => p.s)) / 20) * 20), yMin = Math.min(60, Math.floor(Math.min(...pts.map((p) => p.d)) / 20) * 20);
  const y = (v) => T + (yMax - v) / (yMax - yMin) * (H - T - B);
  const inner = W - L - R - 62, x = (i) => (pts.length === 1 ? L + (W - L - R) / 2 : L + 24 + i * inner / (pts.length - 1));   // room on the right for the numbers
  const f = 'font-family="Nunito, sans-serif"';
  const colour = (v) => (v >= 160 ? 'var(--care-ink)' : v >= 140 ? 'var(--butter-ink)' : 'var(--pri)');
  let s = `<text x="${L}" y="11" font-size="9.5" fill="var(--muted)" ${f}><tspan fill="var(--pri)" font-size="12">●</tspan> top number (systolic)   <tspan fill="var(--muted)" font-size="12">●</tspan> bottom number (diastolic)</text>`;
  s += `<rect x="${L}" y="${y(160)}" width="${W - L - R}" height="${y(140) - y(160)}" fill="var(--butter)" opacity=".7"/><rect x="${L}" y="${T}" width="${W - L - R}" height="${y(160) - T}" fill="var(--care)" opacity=".75"/>`;
  [yMin, 100, 140, yMax].forEach((v) => { s += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/><text x="${L - 5}" y="${y(v) + 3}" text-anchor="end" font-size="9" fill="var(--muted)" ${f}>${v}</text>`; });
  s += `<text x="${L}" y="23" font-size="9.5" fill="var(--muted)" ${f}><tspan fill="var(--butter-ink)" font-size="12">■</tspan> worth a check (top number 140+)   <tspan fill="var(--care-ink)" font-size="12">■</tspan> needs prompt care (160+)</text>`;
  if (pts.length > 1) {
    const path = (k) => pts.map((p, i) => `${i ? 'L' : 'M'}${x(i)},${y(p[k])}`).join(' ');
    s += `<path d="${path('s')}" fill="none" stroke="var(--pri)" stroke-width="2.4" stroke-linejoin="round" opacity=".7"/><path d="${path('d')}" fill="none" stroke="var(--muted)" stroke-width="2" stroke-dasharray="3 4" opacity=".8"/>`;
  }
  const step = Math.ceil(pts.length / 5);
  pts.forEach((p, i) => {
    const cx = x(i), last = i === pts.length - 1;
    s += `<line x1="${cx}" x2="${cx}" y1="${y(p.s)}" y2="${y(p.d)}" stroke="var(--muted)" stroke-width="6" stroke-linecap="round" opacity=".28"/>`;
    s += `<circle cx="${cx}" cy="${y(p.s)}" r="${last ? 6.5 : 5}" fill="${colour(p.s)}" stroke="var(--surface)" stroke-width="2"/><circle cx="${cx}" cy="${y(p.d)}" r="${last ? 5.5 : 4.5}" fill="var(--muted)" stroke="var(--surface)" stroke-width="2"/>`;
    s += `<text x="${cx + 11}" y="${y(p.s) + 4}" font-size="11" font-weight="800" fill="var(--ink)" ${f}>${p.s}</text><text x="${cx + 11}" y="${y(p.d) + 4}" font-size="11" font-weight="700" fill="var(--muted)" ${f}>${p.d}</text>`;
    if (i % step === 0 || last) s += `<text x="${cx}" y="${H - 8}" text-anchor="middle" font-size="9.5" fill="var(--muted)" ${f}>${esc(F.fmtDate(p.date).replace(/ \d{4}$/, ''))}</text>`;
  });
  svg.innerHTML = s;
}
function renderCharts() {
  drawSpark('#spark'); drawSpark('#spark2');
  const pts = bpPoints(), last = pts[pts.length - 1];
  $('#sparkNote').textContent = last ? `Last reading: ${last.s}/${last.d} mmHg${last.w != null ? ` at week ${last.w}` : ''} · ${pts.length} reading${pts.length > 1 ? 's' : ''} saved` : 'Share a report with a blood pressure reading to see the trend.';
}

// ---- timeline of everything the user has done ----
function renderTimeline() {
  const due = S.pregnancy?.estimated_due_date, ev = [];
  for (const r of S.reports) {
    const ok = ['confirmed', 'edited'].includes(r.user_confirmation_status);
    ev.push({ when: r.report_date, kind: 'r', t: r.report_title || `${friendlyType(r.report_type)} report`, s: ok ? 'Confirmed by you · not yet reviewed by a doctor' : r.user_confirmation_status === 'rejected' ? 'You said something was wrong, so it is not used' : 'Waiting for your OK' });
  }
  for (const s of S.symptoms) ev.push({ when: s.timestamp, kind: 's', t: String(s.symptom).replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()), s: `${s.severity && s.severity !== 'unknown' ? `${s.severity} · ` : ''}${s.user_confirmation_status === 'pending' ? 'waiting for your OK' : 'confirmed by you'}` });
  for (const c of S.consultation_history) ev.push({ when: c.timestamp, kind: 'q', t: `You asked: ${truncate(c.query, 70)}`, s: c.evidence?.length ? `Answered with ${c.evidence.length} guideline reference(s)` : 'Answered' });
  for (const h of HO) {
    ev.push({ when: h.sent_at, kind: 'h', t: 'Summary shared with a doctor', s: `Sent by you · ${h.status === 'replied' ? 'replied' : 'waiting for a reply'}` });
    if (h.reply) ev.push({ when: h.reply.replied_at, kind: 'h', t: 'Reply from a doctor', s: 'Short note · not a diagnosis', reply: h.reply, id: h.handoff_id });
  }
  ev.sort((a, b) => String(b.when).localeCompare(String(a.when)));
  $('#tl').innerHTML = ev.length ? ev.map((e) => {
    const w = F.weekAt(e.when, due), open = e.id && openReplies.has(e.id);
    const more = e.reply ? `<button class="btn sm" data-reply="${esc(e.id)}" aria-expanded="${open}">${open ? 'Hide the doctor’s reply' : 'View the doctor’s reply'}</button>${open ? replyCard(e.reply, 'Short note, not a diagnosis or prescription.') : ''}` : '';
    return `<li class="${e.kind === 'q' ? 'q' : e.kind === 'h' ? 'h' : ''}"><div class="w">${w != null ? `WEEK ${w} · ` : ''}${esc(F.fmtDate(e.when))}</div><div class="t">${esc(e.t)}</div><div class="meta">${esc(e.s)}</div>${more}</li>`;
  }).join('') : '<li class="empty">Nothing yet. Share a report or tell me how you feel.</li>';
  $$('#tl [data-reply]').forEach((b) => (b.onclick = () => { const id = b.dataset.reply; if (openReplies.has(id)) openReplies.delete(id); else openReplies.add(id); renderTimeline(); }));
}
const openReplies = new Set();   // doctor replies the person opened in My journey
const friendlyType = (t) => ({ blood_test: 'Blood test', ultrasound: 'Ultrasound', gtt: 'Glucose test', nipt: 'NIPT', other: 'Health' }[t] || String(t || 'Health').replace(/_/g, ' '));
const truncate = (s, n) => (String(s).length > n ? `${String(s).slice(0, n - 1)}…` : String(s));

function renderValues() {
  const reps = confirmedReports().filter((r) => Object.keys(r.extracted_data || {}).length).sort((a, b) => String(b.report_date).localeCompare(String(a.report_date)));
  const latest = reps[0];
  if (!latest) { $('#vals').innerHTML = '<tr><td class="empty" colspan="2">No confirmed results yet.</td></tr>'; $('#valChips').innerHTML = ''; return; }
  const rows = F.metricRows(latest.extracted_data);
  $('#vals').innerHTML = rows.length ? rows.map((r) => `<tr><td>${esc(r.label)}</td><td>${esc(r.value)}</td></tr>`).join('') : '<tr><td class="empty" colspan="2">No readable values in this report.</td></tr>';
  $('#valChips').innerHTML = `<span class="chip">${esc(friendlyType(latest.report_type))} · ${esc(F.fmtDate(latest.report_date))}</span><span class="chip good">Confirmed by you</span><span class="chip">${latest.verified_by_clinician ? 'Reviewed by a doctor' : 'Not yet reviewed by a doctor'}</span>${F.readingQuality(latest.ocr_confidence) ? `<span class="chip sky">${esc(F.readingQuality(latest.ocr_confidence))}</span>` : ''}`;
}

function renderProfile() {
  const p = S.profile, g = S.pregnancy, c = S.consent;
  const edit = (field, label, unit, v) => `<tr><td>${label}</td><td>${v == null ? 'not recorded' : `${v} ${unit}`} <button class="btn sm" data-edit="${field}" data-label="${label}" data-unit="${unit}" data-val="${v ?? ''}">Edit</button></td></tr>`;
  $('#aboutTbl').innerHTML = `<tr><td>Name</td><td>${esc(p.display_name || 'not recorded')}</td></tr><tr><td>Age</td><td>${p.age ?? 'not recorded'}</td></tr>${edit('height_cm', 'Height', 'cm', p.height_cm)}${edit('weight_kg', 'Weight', 'kg', p.weight_kg)}<tr><td>Language</td><td>${esc(p.preferred_language || 'not recorded')}</td></tr>`;
  $$('[data-edit]').forEach((b) => (b.onclick = () => editField(b.dataset.edit, b.dataset.label, b.dataset.unit, b.dataset.val === '' ? null : Number(b.dataset.val))));
  $$('[data-consent]').forEach((b) => (b.onclick = () => changeSharing(b.dataset.consent === 'on')));
  const on = (v) => (v ? '<span class="ok">On</span>' : 'Off');
  const asked = !!c.consent_given_at;
  $('#choicesTbl').innerHTML = `<tr><td>Keep my records</td><td>${asked ? on(c.allow_record_storage) : 'Not asked yet'}</td></tr><tr><td>Share a summary with a doctor if my risk is high</td><td>${asked ? on(c.allow_external_escalation) : 'Not asked yet'} <button class="btn sm" data-consent="${asked && c.allow_external_escalation ? 'off' : 'on'}">${asked && c.allow_external_escalation ? 'Turn off' : 'Turn on'}</button></td></tr><tr><td>Tell my family contact</td><td>${asked ? on(c.allow_family_notification) : 'Not asked yet'}</td></tr>`;
  $('#pregTbl').innerHTML = g ? `<tr><td>Week</td><td>${g.gestational_week ?? 'not recorded'}${g.gestational_day != null ? ` weeks, ${g.gestational_day} days` : ''}</td></tr><tr><td>Due date</td><td>${esc(F.fmtDate(g.estimated_due_date) || 'not recorded')}</td></tr><tr><td>Pregnancies / births</td><td>${g.gravida ?? '–'} / ${g.para ?? '–'}</td></tr>` : '<tr><td class="empty">No active pregnancy recorded.</td></tr>';
  const hist = S.medical_history || [];
  $('#histTbl').innerHTML = hist.length ? hist.map((h) => `<tr><td>${esc(h.record_type === 'allergy' ? `Allergy · ${h.allergen}` : h.record_type === 'medication' ? `Medicine · ${h.medication_name}` : h.condition_name || h.surgery_name || h.family_condition || h.record_type)}</td><td>${esc(h.reaction_type ? `${h.reaction_type}${h.reaction_severity && h.reaction_severity !== 'unknown' ? `, ${h.reaction_severity}` : ''}` : h.status || '')}</td></tr>`).join('') : '<tr><td class="empty">Nothing recorded.</td></tr>';
}

// =====================================================================================================
// Sheets, toasts, navigation
// =====================================================================================================
const openSheet = (html) => { $('#sheet').innerHTML = html; $('#veil').hidden = false; };
const closeSheet = () => { $('#veil').hidden = true; };
function toast(t) { const e = el('div', 'toast', esc(t)); document.body.append(e); setTimeout(() => e.remove(), 2400); }
function go(v) { $$('.view').forEach((x) => x.classList.toggle('on', x.id === `v-${v}`)); $$('[data-v]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.v === v))); window.scrollTo(0, 0); if (v === 'chat') $('#feed').scrollTop = $('#feed').scrollHeight; if (v === 'records') loadRecords(); }

// =====================================================================================================
// Chat
// =====================================================================================================
// ---- the conversation survives leaving the page (switching to another role, closing the tab): kept in THIS browser, per patient ----
const CHAT_KEY = `rj_chat_${USER}`, CHAT_MAX = 60;
let replaying = false;
const chatLog = () => { try { const v = JSON.parse(localStorage.getItem(CHAT_KEY) || '[]'); return Array.isArray(v) ? v : []; } catch { return []; } };
function remember(role, html, mood = 'happy') {
  if (replaying || !String(html || '').trim()) return;
  let log = [...chatLog(), { r: role, h: String(html), m: mood, t: new Date().toISOString() }].slice(-CHAT_MAX);
  for (;;) { try { localStorage.setItem(CHAT_KEY, JSON.stringify(log)); return; } catch { if (log.length < 2) return; log = log.slice(1); } }   // storage full: drop the oldest
}
function say(html, mood = 'happy', persist = true) {
  const m = el('div', 'msg bot'); m.innerHTML = `${pip(mood)}<div class="col">${html}</div>`; $('#feed').append(m);
  if (persist) remember('bot', html, mood);
  if (!replaying) m.scrollIntoView({ block: 'end' });
  return m;
}
function me(html) { const m = el('div', 'msg user', html); $('#feed').append(m); remember('user', html); if (!replaying) m.scrollIntoView({ block: 'end' }); return m; }
/** Show the earlier conversation again, read-only (buttons and fields are removed: they belonged to that moment). */
function replayChat(log) {
  replaying = true;
  for (const e of log) { const m = e.r === 'user' ? me(e.h) : say(e.h, e.m || 'happy', false); m.querySelectorAll('button, input, textarea, select').forEach((x) => x.remove()); }
  replaying = false;
  const note = el('div', 'meta', 'Earlier conversation above. Your saved records are in My records.');
  note.style.cssText = 'text-align:center;padding:6px 0';
  $('#feed').append(note);
  $('#feed').scrollTop = $('#feed').scrollHeight;
}
const GREETING = '<div class="bubble">Hi, I’m Pip. I keep your pregnancy notes, read your reports, answer questions from trusted guidelines and watch for warning signs. <b>I never save anything to your record without your OK.</b></div>';
function quick(list) { const q = $('#quick'); q.innerHTML = ''; list.forEach((t) => { const b = el('button', '', esc(t)); b.onclick = () => { q.innerHTML = ''; send(t); }; q.append(b); }); }
async function think() { const t = say('<div class="bubble"><span class="typing"><i></i><i></i><i></i></span></div>', 'happy', false); return () => t.remove(); }
const QUICK = ['My blood test result looks abnormal, should I worry?', 'I have vaginal bleeding since this morning'];

const trail = (id, lines) => `<details class="more"><summary>Details for your care team</summary><div class="audit"><span>request <b>${esc(id || '–')}</b></span>${lines.map((l) => `<span>${l}</span>`).join('')}</div></details>`;
const stepLine = (wf) => (wf && wf.steps && wf.steps.length ? `steps: ${wf.steps.map((s) => esc(s.step)).join(' → ')}` : '');

/** Care / watch panel for a risk result (Agent 4 level + plain next step). */
const waitingForDoctor = () => HO.some((h) => h.status === 'pending');
function riskPanel(lv, { evidence = [], requestId, wf, basisNote, who, ask = false }) {
  const R = F.riskOf(lv);
  const hits = evidence.filter((e) => e && e.kind === 'hit');
  const why = hits.length ? `<ul>${hits.slice(0, 4).map((h) => `<li>${esc(h.rationale)}</li>`).join('')}</ul>` : '';
  const rules = hits.map((h) => `<b>${esc(h.rule_id)}</b> ${esc(h.rationale)}${h.observed != null ? ` · ${esc(h.observed)} vs ${esc(h.threshold || '')}` : ''}`);
  const high = lv === 'HIGH';
  const tagHtml = `<span class="tag ${high ? '' : 'watch'}">${flag('#fff', 16)} ${esc(R.tag[0] + R.tag.slice(1).toLowerCase())} risk</span>`;
  return `<div class="panel ${high ? 'care' : 'watch'}">${tagHtml}<h3 class="${high ? 'redtxt' : ''}" style="font-size:20px">${esc(R.lead)}</h3><div class="${high ? 'redtxt' : ''}">${esc(R.act)}${high ? ' Go at once if you get a headache, blurred vision or pain in your upper tummy.' : ''}</div>${why ? `<div><b>Why:</b>${why}</div>` : ''}${basisNote ? `<div class="meta">${esc(basisNote)}</div>` : ''}<div class="meta">This is a rule-based notice, not a diagnosis.</div>${ask ? '<div><button class="btn sm care" data-ask>Ask a doctor to look at this</button></div>' : ''}${trail(requestId, [...rules, stepLine(wf)].filter(Boolean))}</div>`;
}

function unavailablePanel(text) { return `<div class="panel care"><span class="tag">Important</span><div class="redtxt"><b>${esc(text)}</b></div><div>This is not a low-risk result. If you are worried, please contact your care team.</div></div>`; }

/** Show the reply of /chat (single agent output or composite). */
function renderChatReply(reply) {
  const wf = reply.workflow || {};
  const check = reply.risk_check;
  const notice = reply.safety_notice;
  if (check) {
    if (check.completed && (check.risk_level === 'HIGH' || check.risk_level === 'MODERATE')) {
      const note = (check.basis?.unconfirmed_message_symptoms || []).length ? 'I used what you told me for this check only. It has not been added to your record.' : '';
      say(riskPanel(check.risk_level, { evidence: check.evidence || [], requestId: wf.request_id, wf, basisNote: note }), check.risk_level === 'HIGH' ? 'care' : 'happy');
    } else if (!check.completed) say(unavailablePanel('I couldn’t finish the risk check just now.'), 'care');
  }
  const results = reply.results || null;
  const main = results ? (results.consult || results.extract_from_message || Object.values(results)[0]) : reply;
  const consult = results ? results.consult : (reply.agent === 'consultant' ? reply : null);
  const extract = results ? results.extract_from_message : (reply.agent === 'health_record' ? reply : null);
  const proposals = F.proposalsOf(reply);

  if (reply.error && !results?.consult && !main) { say(`<div class="bubble">${esc(reply.error)}</div>`); return; }
  if (consult) {
    if (consult.status === 'error') say(`<div class="bubble">I couldn’t answer that just now. ${esc(consult.error || '')}</div>`);
    else {
      const { text, sources } = F.splitAnswer(consult.summary, results ? '' : notice?.text);
      say(`<div class="bubble">${F.citeHtml(text)}${sources.length ? `<div class="sources">${sources.map((s) => `<span>${esc(s)}</span>`).join('')}</div>` : ''}</div>`);
    }
  } else if (extract && !proposals.length && !results) {
    const { text } = F.splitAnswer(extract.summary, notice?.text);
    say(`<div class="bubble">${esc(text)}</div>`);
  }
  if (proposals.length) proposalCard(proposals, 'Here is what I picked up from your message. Nothing is saved yet.');
}

// =====================================================================================================
// Cards that wait for her OK, and the step-by-step care flow that follows a save:
//   saved -> a calm explanation (Agent 3) -> "shall I check your risk?" -> (yes) the risk rules ->
//   "shall I send a summary to a doctor?" -> (yes) the hand-off.   Every step waits for her; nothing runs or is sent by itself.
// =====================================================================================================
let flowFrom = null;     // 'records' when the flow was started from My records: the end offers a way back

/** The editor for a report's numbers (used on a card before saving and on a saved report). e = {values, title, date}. */
function editorMarkup(e, fallbackName) {
  const keys = F.orderKeys(Object.keys(e.values));
  const addable = F.ADDABLE.filter((k) => !(k in e.values));
  return `<div class="edit-grid">${keys.map((k) => `<label for="ev-${k}">${esc(F.friendly(k))}</label><input class="field" id="ev-${k}" data-k="${esc(k)}" type="number" step="any" inputmode="decimal" value="${esc(e.values[k])}"><span class="u">${esc(k.endsWith('_unit_unknown') ? 'unit not stated' : F.unitFor(k) || '')}</span><button class="btn sm" data-rm="${esc(k)}" aria-label="Remove ${esc(F.friendly(k))}" ${keys.length < 2 ? 'disabled' : ''}>✕</button>`).join('')}</div>
    ${addable.length ? `<div class="rec-actions"><select class="field" id="addKey" aria-label="Add a value" style="flex:1;min-width:0"><option value="">Add a value…</option>${addable.map((k) => `<option value="${esc(k)}">${esc(F.friendly(k))}${F.unitFor(k) ? ` (${esc(F.unitFor(k))})` : ''}</option>`).join('')}</select><button class="btn sm" data-ed="add">Add</button></div>` : ''}
    <label class="meta" style="display:grid;gap:4px">Report name<input class="field" id="evTitle" maxlength="120" value="${esc(e.title)}" placeholder="${esc(fallbackName)}"></label>
    <label class="meta" style="display:grid;gap:4px">Report date<input class="field" id="evDate" type="date" max="${new Date().toISOString().slice(0, 10)}" value="${esc(e.date)}"></label>`;
}
function wireEditor(root, e, redraw) {
  root.querySelectorAll('[data-k]').forEach((i) => (i.oninput = () => { e.values[i.dataset.k] = i.value; }));
  root.querySelectorAll('[data-rm]').forEach((b) => (b.onclick = () => { if (Object.keys(e.values).length > 1) { delete e.values[b.dataset.rm]; redraw(); } }));
  const t = root.querySelector('#evTitle'); if (t) t.oninput = () => { e.title = t.value; };
  const d = root.querySelector('#evDate'); if (d) d.oninput = () => { e.date = d.value; };
  const add = root.querySelector('[data-ed=add]');
  if (add) add.onclick = () => { const k = root.querySelector('#addKey').value; if (k) { e.values[k] = ''; redraw(); const i = root.querySelector(`[data-k="${k}"]`); if (i) i.focus(); } };
}

/** "Edit values" on a report card: fix what was read wrongly BEFORE saving. The card is updated; she still taps "Yes, save". */
function editCardValues(p, onApplied) {
  const nv = p.new_value || {};
  const e = { values: Object.fromEntries(Object.entries(nv.extracted_data || {}).filter(([, v]) => typeof v === 'number' && Number.isFinite(v))), title: nv.report_title || '', date: String(nv.report_date || '').slice(0, 10) };
  const draw = () => {
    openSheet(`<h2 id="sheetT">Edit the values</h2><div class="meta">Fix anything I read wrongly, remove a value, or add one. Nothing is saved yet: you will still tap “Yes, save” on the card.</div>${editorMarkup(e, 'This report')}<div class="rec-actions"><button class="btn pri" id="ceApply">Use these values</button><button class="btn" id="ceCancel">Cancel</button></div><div class="err" id="ceErr" role="alert"></div>`);
    wireEditor($('#sheet'), e, draw);
    $('#ceCancel').onclick = closeSheet;
    $('#ceApply').onclick = async () => {
      for (const [k, v] of Object.entries(e.values)) if (v === '' || !Number.isFinite(Number(v))) { $('#ceErr').textContent = `Please enter a number for ${F.friendly(k)}.`; return; }
      const body = { values: Object.fromEntries(Object.entries(e.values).map(([k, v]) => [k, Number(v)])), report_date: e.date || undefined };
      if (e.title.trim()) body.title = e.title.trim();
      try { const r = await api.editPending(USER, p.pending_id, body); closeSheet(); onApplied(r.new_value); toast('Values updated. Check them, then tap “Yes, save”.'); }
      catch (err) { $('#ceErr').textContent = niceError(err); }
    };
  };
  draw();
}

/** Confirm card for pending proposals (report values, a symptom, or a pregnancy update). */
function proposalCard(proposals, intro, note = '') {
  const ids = proposals.map((p) => p.pending_id);
  const props = proposals.map((p) => ({ ...p }));
  const sev = {};
  let words = '', baseWords = null;
  const card = el('div', 'panel');
  const m = say(`<div class="bubble">${esc(intro)}</div>`, 'happy', false); m.querySelector('.col').append(card); m.scrollIntoView({ block: 'end' });
  const isSym = (p) => p.target_table === 'symptoms' && p.new_value && typeof p.new_value === 'object';
  const lock = () => card.querySelectorAll('button, textarea').forEach((b) => (b.disabled = true));

  function paint() {
    const box = card.querySelector('.wordsbox'); if (box) words = box.value;           // keep what she typed when the card is redrawn
    const described = props.map((p) => ({ p, d: F.describeProposal(p) }));
    const symptoms = described.filter(({ p }) => isSym(p));
    for (const { p } of symptoms) if (!(p.pending_id in sev)) sev[p.pending_id] = p.new_value.severity && p.new_value.severity !== 'unknown' ? p.new_value.severity : '';
    if (symptoms.length && baseWords === null) { baseWords = String(symptoms[0].p.new_value.user_description || ''); words = baseWords; }
    const hasReport = described.some(({ d }) => d.kind === 'report');
    const sevPicker = ({ p }) => `<div class="sevpick" data-pid="${esc(p.pending_id)}" role="group" aria-label="How bad is ${esc(String(p.new_value.symptom).replace(/_/g, ' '))}"><span class="meta">How bad is it?</span>${['mild', 'moderate', 'severe'].map((s) => `<button type="button" class="chip" data-sev="${s}" aria-pressed="${sev[p.pending_id] === s}">${s}</button>`).join('')}</div>`;
    const symptomBody = symptoms.length ? `${symptoms.map((x) => `<div><div class="eyebrow">A symptom</div><div><b>${esc(String(x.p.new_value.symptom).replace(/_/g, ' '))}</b></div>${sevPicker(x)}</div>`).join('')}<label class="meta" style="display:grid;gap:4px">Your words. Your doctor will read this exactly as written, so add anything that matters (when it started, how much, what else you notice).<textarea class="field wordsbox" rows="4" maxlength="1000" style="border-radius:16px">${esc(words)}</textarea></label>${symptoms.some(({ p }) => !sev[p.pending_id]) ? '<div class="meta">Tell me how bad it is so your doctor knows. If you leave it, I note it as “not said”.</div>' : ''}` : '';
    const others = described.filter(({ p }) => !isSym(p)).map(({ d }) => `<div><div class="eyebrow">${esc(d.title)}</div><table class="vals">${d.rows.map((r) => `<tr><td>${esc(r.label)}</td><td>${esc(r.value)}</td></tr>`).join('')}</table>${d.quality != null ? `<div class="chips">${d.edited ? '<span class="chip good">Edited by you</span>' : `<span class="chip sky">${esc(F.readingQuality(d.quality))}</span>`}${d.date ? `<span class="chip">Report dated ${esc(F.fmtDate(d.date))}</span>` : ''}</div>${d.edited ? '' : '<div class="meta">If a number has no unit, I say so instead of guessing.</div>'}` : ''}</div>`).join('');
    card.innerHTML = `<h3>${hasReport ? 'Do these look right?' : 'Add this to your record?'}</h3>${symptomBody}${others}${hasReport ? '<div class="meta">Something wrong? Tap “Edit values” to fix it before saving.</div>' : ''}${note ? `<div class="meta"><b>${esc(note)}</b></div>` : ''}<div class="cardbtns"><button class="btn pri" data-a="ok">Yes, save</button>${hasReport ? '<button class="btn" data-a="edit">Edit values</button>' : ''}<button class="btn" data-a="no">Discard</button></div>`;
    card.querySelectorAll('.sevpick').forEach((g) => g.querySelectorAll('[data-sev]').forEach((b) => (b.onclick = () => {
      const pid = g.dataset.pid, same = sev[pid] === b.dataset.sev; sev[pid] = same ? '' : b.dataset.sev;      // tap again to clear
      g.querySelectorAll('[data-sev]').forEach((x) => x.setAttribute('aria-pressed', String(x.dataset.sev === sev[pid])));
    })));
    const edit = card.querySelector('[data-a=edit]');
    if (edit) edit.onclick = () => { const target = props.find((p) => p.target_table === 'reports'); if (target) editCardValues(target, (nv) => { target.new_value = nv; paint(); }); };
    card.querySelector('[data-a=ok]').onclick = async () => {
      const wordsBox = card.querySelector('.wordsbox'), typedWords = (wordsBox ? wordsBox.value : words).trim();
      lock();
      try {
        for (const { p } of symptoms) {          // what she picked and wrote is saved with the symptom (and is what the doctor sees)
          const patch = {}, was = p.new_value.severity && p.new_value.severity !== 'unknown' ? p.new_value.severity : '';
          if ((sev[p.pending_id] || '') !== was) patch.severity = sev[p.pending_id] || 'unknown';
          if (typedWords !== (baseWords || '').trim()) patch.user_description = typedWords;
          if (Object.keys(patch).length) await api.editPending(USER, p.pending_id, patch);
        }
        const out = await api.confirm(USER, ids, false);          // save only: the risk check is a later step she agrees to
        card.append(el('div', 'ok', '✓ Saved to your record')); remember('bot', savedSummary(described, intro));
        await afterSave(out);
      } catch (e) { card.append(el('div', 'meta', esc(F.errorText(e)))); }
      await refresh();
    };
    card.querySelector('[data-a=no]').onclick = async () => {
      lock();
      try { await api.reject(USER, ids); card.append(el('div', 'meta', 'Okay. Nothing was saved.')); remember('bot', '<div class="bubble">Okay. Nothing was saved.</div>'); } catch (e) { card.append(el('div', 'meta', esc(F.errorText(e)))); }
      await refresh();
    };
  }
  paint();
}

/** What the card said, as a short static note for the remembered conversation. */
function savedSummary(described, intro) {
  const rows = described.flatMap(({ d }) => d.rows.map((r) => `${r.label}: ${r.value}`));
  const shown = rows.slice(0, 8);
  return `<div class="panel good"><b>Saved to your record</b><div class="meta">${shown.map(esc).join(' · ')}${rows.length > shown.length ? ` · and ${rows.length - shown.length} more (see My records)` : ''}</div></div>`;
}

const answerHtml = (summary) => { const { text, sources } = F.splitAnswer(summary, ''); return `<div class="bubble">${F.citeHtml(text).replace(/\n/g, '<br>')}${sources.length ? `<div class="sources">${sources.map((s) => `<span>${esc(s)}</span>`).join('')}</div>` : ''}</div>`; };
const cardNote = (card, text, persist = true) => { card.append(el('div', 'meta', esc(text))); if (persist) remember('bot', `<div class="bubble">${esc(text)}</div>`); };
const choiceCard = (html) => { const card = el('div', 'panel', html); const m = say('', 'happy', false); m.querySelector('.col').append(card); m.scrollIntoView({ block: 'end' }); return card; };

/** After a save: explain it (step 1), then offer the risk check (step 2). Nothing else runs on its own. */
async function afterSave(out) {
  if (out.status === 'error') { say(`<div class="bubble">${esc(out.summary || 'That did not work.')}</div>`); return; }
  if (out.status === 'needs_info') { say(`<div class="bubble">${esc(out.summary)}</div>`); return; }
  const su = out.state_update || {};
  const reportIds = (su.reports || []).map((r) => r.report_id), symptomIds = (su.symptoms || []).map((s) => s.symptom_id);
  if (!reportIds.length && !symptomIds.length) return;                    // for example a profile change: nothing to explain
  const origin = flowFrom; flowFrom = null;
  const done = await think();
  let interp = null;
  try { interp = await api.interpret(USER, reportIds, symptomIds); } catch { interp = null; }
  done();
  if (interp && interp.status === 'success') say(answerHtml(interp.summary));
  else say(`<div class="bubble">Your record is saved. I couldn’t write an explanation just now, but I can still check your risk level if you like.</div>`);
  riskOfferCard();
  if (origin === 'records') say('<div class="bubble">All done here? <button class="btn sm" data-back-records>Back to My records</button></div>', 'happy', false);
}

/** Step 2: ask before the rule table is used. */
function riskOfferCard() {
  const card = choiceCard('<b>Shall I check your risk level?</b><div>I compare everything saved in your record with a fixed rule table, and I show you why for any result. It is not a diagnosis, it takes a moment, and it sends nothing to anyone.</div><div class="cardbtns"><button class="btn pri" data-r="yes">Yes, check my risk</button><button class="btn" data-r="no">Not now</button></div>');
  const lock = () => card.querySelectorAll('button').forEach((b) => (b.disabled = true));
  card.querySelector('[data-r=yes]').onclick = async () => { lock(); await runRiskCheck(); };
  card.querySelector('[data-r=no]').onclick = async () => { lock(); cardNote(card, 'Okay. I won’t check now. I’ll keep a reminder at the top of the page, and you can ask me any time.'); await refresh(); };
}

/** Step 3: run the risk rules (she agreed), show why, and, if it matters, offer to involve a doctor (step 4). */
async function runRiskCheck() {
  go('chat');
  const done = await think();
  let r = null;
  try { r = (await api.assessRisk(USER)).risk; } catch (e) { done(); say(`<div class="bubble">${esc(F.errorText(e))}</div>`); return null; }
  done();
  if (!r.completed) { say(unavailablePanel('I couldn’t finish the risk check just now.'), 'care'); return r; }
  const lv = r.risk_level;
  if (lv === 'HIGH' || lv === 'MODERATE') say(riskPanel(lv, { evidence: r.evidence || [], requestId: r.request_id, wf: {}, basisNote: 'This level looks at everything saved in your record, earlier readings and symptoms included, not only what you just saved.' }), lv === 'HIGH' ? 'care' : 'happy');
  else if (lv === 'LOW') say('<div class="panel good"><b>I checked your record: nothing needing action was found.</b><div class="meta">Keep to your routine check-ups and tell me about any new symptoms.</div></div>');
  else say(`<div class="bubble">I checked, but I need more information to give a risk level. ${esc((r.next_action || [])[0] || '')}</div>`);
  await refresh();
  if (lv === 'HIGH' || lv === 'MODERATE') doctorOfferCard(lv);
  return r;
}

/** Step 4: ask before anything goes to a doctor. */
function doctorOfferCard(lv) {
  if (waitingForDoctor()) { say('<div class="bubble">A summary is already with a doctor. I’ll show their reply here and in My journey.</div>'); return; }
  const high = lv === 'HIGH';
  const card = choiceCard(`<b>${high ? 'I suggest talking to a doctor soon.' : 'You may want a doctor to look at this.'}</b><div>I can send a short summary to a doctor for further advice: what you confirmed, under a pseudonym, in a standard medical format. In this prototype it goes to a simulated clinician inbox. <b>Nothing is sent unless you say yes now.</b></div><div class="cardbtns"><button class="btn care" data-d="yes">Yes, send a summary</button><button class="btn" data-d="no">Not now</button></div>`);
  const lock = () => card.querySelectorAll('button').forEach((b) => (b.disabled = true));
  card.querySelector('[data-d=yes]').onclick = async () => { lock(); card.append(el('div', 'ok', '✓ Okay, sending')); await askDoctor(); };
  card.querySelector('[data-d=no]').onclick = () => { lock(); cardNote(card, 'Okay. Nothing was sent. You can tap “Ask a doctor to look at this” on the right at any time.'); };
}

/** The "I shared a summary" message. `byPatient`: she asked for it (otherwise it went out under her standing OK). */
function sentCard(shared = [], byPatient) {
  return `<div class="bubble"><b>I shared a short summary with a doctor, as you asked.</b> I’ll show their reply here and in My journey. If your symptoms get worse, don’t wait: seek care now.<details class="more" style="margin-top:8px"><summary>What was shared</summary><ul class="share" style="margin:6px 0 0;padding-left:20px">${shared.map((s) => `<li>${esc(s)}</li>`).join('')}</ul><div class="chips" style="margin:8px 0"><span class="chip sky">Standard format: HL7 FHIR R4</span><span class="chip good">You asked for this</span></div></details><div class="meta" style="margin-top:6px">Prototype: this goes to a simulated clinician inbox. No real doctor receives it.</div></div>`;
}

/** My profile: switch sharing on or off. The server records the change in the audit log first. */
async function changeSharing(allow) {
  try { await api.setConsent(USER, allow); toast(allow ? 'Sharing with a doctor is on' : 'Sharing with a doctor is off'); }
  catch (e) { toast(F.errorText(e)); }
  await refresh();
}

/** The patient taps "Ask a doctor to look at this" (allowed at Moderate or High risk). */
async function askDoctor() {
  if (busy) return;
  go('chat');
  try {
    const out = await api.share(USER);
    say(out.already_sent ? '<div class="bubble">A summary is already with a doctor. I’ll show their reply here and in My journey.</div>' : sentCard(out.shared, true));
    $$('#feed [data-ask]').forEach((b) => b.remove());   // older notices no longer need the button
  } catch (e) {
    if (e.code === 'consent_pending' || e.code === 'consent_denied') consentCard({ denied: e.code === 'consent_denied', sendAfter: true });
    else if (e.code === 'risk_not_elevated') say('<div class="bubble">Your current check does not show a Moderate or High risk, so there is nothing to send yet. If you feel unwell, please contact your obstetrician or hospital. You can also tell me how you feel and I’ll check again.</div>');
    else if (e.code === 'no_assessment') say('<div class="bubble">I haven’t run a risk check yet. Share a report, type your numbers or tell me how you feel first.</div>');
    else say(`<div class="bubble">${esc(F.errorText(e))}</div>`);
  }
  await refresh();
}

/** Ask (or re-ask) whether a short summary may be shared with a doctor. The answer is stored and can be changed in My profile. */
function consentCard({ denied = false, sendAfter = false } = {}) {
  const card = el('div', 'panel care', `<b>${denied ? 'Sharing with a doctor is switched off.' : 'May I share a short summary with a doctor?'}</b><div>${denied ? 'Your result needs attention. If you change your mind I can send a short summary now.' : 'Your result needs attention, and I haven’t asked you about this yet.'} It contains only what you confirmed (your week, the readings and the risk level), under a pseudonym, in a standard medical format. In this prototype it goes to a simulated clinician inbox. You can change this any time in My profile.</div><div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn care" data-c="yes">Yes, share it</button><button class="btn" data-c="no">${denied ? 'Keep it off' : 'No, not now'}</button></div>`);
  const m = say('', 'care'); m.querySelector('.col').append(card); m.scrollIntoView({ block: 'end' });
  const lock = () => card.querySelectorAll('button').forEach((b) => (b.disabled = true));
  card.querySelector('[data-c=yes]').onclick = async () => {
    lock();
    try {
      await api.setConsent(USER, true);
      card.append(el('div', 'ok', '✓ Saved: sharing is on')); remember('bot', '<div class="bubble">Sharing with a doctor is on.</div>');
      if (sendAfter) { const out = await api.share(USER); say(out.already_sent ? '<div class="bubble">A summary is already with a doctor.</div>' : sentCard(out.shared, true)); }
    } catch (e) { card.append(el('div', 'meta', esc(F.errorText(e)))); }
    await refresh();
  };
  card.querySelector('[data-c=no]').onclick = async () => {
    lock();
    try { await api.setConsent(USER, false); card.append(el('div', 'meta', 'Okay. Nothing will be shared. If you are worried, please contact your obstetrician or hospital yourself.')); remember('bot', '<div class="bubble">Okay. Nothing will be shared. If you are worried, please contact your obstetrician or hospital yourself.</div>'); }
    catch (e) { card.append(el('div', 'meta', esc(F.errorText(e)))); }
    await refresh();
  };
}

async function send(text) {
  if (busy || !text.trim()) return;
  busy = true; go('chat'); me(esc(text)); $('#quick').innerHTML = '';
  const done = await think();
  try { const reply = await api.chat(USER, text, SESSION); done(); renderChatReply(reply); }
  catch (e) { done(); say(`<div class="bubble">${esc(F.errorText(e))}</div>`); }
  busy = false; await refresh(); quick(QUICK);
}

async function uploadFile(file) {
  if (busy || !file) return;
  busy = true; go('chat'); me(`📄 ${esc(file.name)} <span style="opacity:.8;font-size:13px">· ${Math.max(1, Math.round(file.size / 1024))} KB</span>`);
  say(`<div class="bubble">Thank you, I’ve received <b>${esc(file.name)}</b>. I’m reading it now. Then you can check the numbers and save them.</div>`);
  const done = await think();
  try {
    const out = await api.upload(USER, SESSION, file); done();
    const proposals = F.proposalsOf(out);
    if (proposals.length) proposalCard(proposals, 'Here is what I read from your report. Nothing is saved yet.', (String(out.summary || '').split('Note: ')[1] || '').trim());
    else say(`<div class="bubble">${esc(out.summary || 'I couldn’t read anything from that file.')}<div class="meta" style="margin-top:6px">A clearer PDF or photo may help. Nothing was saved.</div></div>`);
  } catch (e) { done(); say(`<div class="bubble">${esc(F.errorText(e))}</div>`); }
  busy = false; await refresh(); quick(QUICK);
}
const SAMPLES = {
  pdf: ['sample/antenatal_check.pdf', 'antenatal_check_sample.pdf', 'application/pdf'],
  photo: ['sample/phone_photo_report.jpg', 'phone_photo_report.jpg', 'image/jpeg'],
  cbc: ['sample/cbc_blood_count.pdf', 'cbc_blood_count.pdf', 'application/pdf'],
  visit: ['sample/antenatal_visit_record.pdf', 'antenatal_visit_record.pdf', 'application/pdf'],
};
async function uploadSample(kind = 'pdf') {
  const [path, name, type] = SAMPLES[typeof kind === 'string' ? kind : 'pdf'] || SAMPLES.pdf;
  try { const r = await fetch(path); const blob = await r.blob(); await uploadFile(new File([blob], name, { type })); }
  catch { say('<div class="bubble">I couldn’t load the sample report.</div>'); }
}

// ---- profile edit: propose (/profile/edit) -> user confirms (/confirm) or cancels (/cancel) ----
function editField(field, label, unit, current) {
  openSheet(`<h2 id="sheetT">Update your ${esc(label.toLowerCase())}</h2><div class="meta">I’ll show you the change first. It is saved only after you confirm.</div><input class="field" id="fIn" type="number" step="0.1" min="1" value="${current ?? ''}" aria-label="${esc(label)} in ${esc(unit)}"><div style="display:flex;gap:8px"><button class="btn pri" id="fRev">Review change</button><button class="btn" id="fCan">Cancel</button></div><div class="meta" id="fErr"></div>`);
  $('#fCan').onclick = closeSheet;
  $('#fRev').onclick = async () => {
    const v = parseFloat($('#fIn').value);
    if (!(v > 0) || v === current) { $('#fErr').textContent = 'Enter a different number.'; return; }
    try {
      const out = await api.editProfile(USER, SESSION, 'users', S.user_id, field, v);
      const prop = (out.evidence || []).find((e) => e.pending_id);
      if (!prop) throw new ApiError(0, out.summary || 'I couldn’t prepare that change.');
      openSheet(`<h2 id="sheetT">Save this change?</h2><table class="vals"><tr><td>${esc(label)}</td><td>${current ?? '–'} ${esc(unit)} → ${v} ${esc(unit)}</td></tr></table><div style="display:flex;gap:8px"><button class="btn pri" id="fOk">Yes, save it</button><button class="btn" id="fNo">No</button></div><div class="meta" id="fErr2"></div>`);
      $('#fNo').onclick = async () => { closeSheet(); try { await api.cancel(USER, [prop.pending_id]); } catch { /* it expires on its own */ } await refresh(); };
      $('#fOk').onclick = async () => { try { await api.confirm(USER, [prop.pending_id]); closeSheet(); toast('Saved to your profile'); await refresh(); } catch (e) { $('#fErr2').textContent = F.errorText(e); } };
    } catch (e) { $('#fErr').textContent = F.errorText(e); }
  };
}

// ---- type my numbers: written as one plain sentence, so Pip reads it exactly like a report line and asks for my OK ----
const NUMS = [
  { id: 'nSys', label: 'Blood pressure, top number', unit: 'mmHg', ph: '120', min: 60, max: 260 },
  { id: 'nDia', label: 'Blood pressure, bottom number', unit: 'mmHg', ph: '80', min: 30, max: 180 },
  { id: 'nGlu', label: 'Fasting blood sugar', unit: 'mmol/L', ph: '4.8', min: 1, max: 40, step: '0.1' },
  { id: 'nHb', label: 'Hemoglobin', unit: 'g/dL', ph: '11.5', min: 3, max: 25, step: '0.1' },
  { id: 'nPlt', label: 'Platelet count', unit: '×10⁹/L', ph: '210', min: 5, max: 1500 },
];
function typeNumbers() {
  const today = new Date().toISOString().slice(0, 10);
  openSheet(`<h2 id="sheetT">Type my numbers</h2><div class="meta">Fill in only what you have. I’ll show you what I understood before anything is saved.</div>
    <div style="display:grid;gap:8px">${NUMS.map((n) => `<label class="meta" style="display:grid;gap:3px">${esc(n.label)} (${esc(n.unit)})<input class="field" id="${n.id}" type="number" inputmode="decimal" min="${n.min}" max="${n.max}" step="${n.step || 1}" placeholder="e.g. ${n.ph}"></label>`).join('')}
    <label class="meta" style="display:grid;gap:3px">Date of the reading<input class="field" id="nDate" type="date" max="${today}" value="${today}"></label></div>
    <div style="display:flex;gap:8px"><button class="btn pri" id="nGo">Review</button><button class="btn" id="nCan">Cancel</button></div><div class="meta" id="nErr" role="alert"></div>`);
  $('#nCan').onclick = closeSheet;
  $('#nGo').onclick = () => {
    const v = (id) => { const raw = $(`#${id}`).value.trim(); return raw === '' ? null : Number(raw); };
    const sys = v('nSys'), dia = v('nDia'), glu = v('nGlu'), hb = v('nHb'), plt = v('nPlt'), date = $('#nDate').value;
    const bad = NUMS.find((n) => { const x = v(n.id); return x != null && !(x >= n.min && x <= n.max); });
    if (bad) { $('#nErr').textContent = `${bad.label}: please enter a value between ${bad.min} and ${bad.max} ${bad.unit}.`; return; }
    if ((sys == null) !== (dia == null)) { $('#nErr').textContent = 'Blood pressure needs both the top and the bottom number.'; return; }
    const parts = [];
    if (sys != null) parts.push(`Blood pressure ${sys}/${dia} mmHg.`);
    if (glu != null) parts.push(`Fasting glucose ${glu} mmol/L.`);
    if (hb != null) parts.push(`Hemoglobin ${hb} g/dL.`);
    if (plt != null) parts.push(`Platelet count ${plt} x10^9/L.`);
    if (!parts.length) { $('#nErr').textContent = 'Type at least one number.'; return; }
    if (date) parts.push(`Date: ${date}.`);
    closeSheet(); send(`My numbers. ${parts.join(' ')}`);
  };
}

// =====================================================================================================
// My records: everything she saved, as a queue. Open one to see it, correct it, withdraw it or restore it.
// =====================================================================================================
let RECORDS = null;                                   // GET /users/{id}/records
const rec = { filter: 'all', q: '', open: null, edit: null, notice: null };   // open: {kind, id}; edit: {values, title, date, review}
const SRC = { typed: 'Typed by you', pdf: 'PDF', photo: 'Photo', file: 'File', chat: 'From chat', other: 'Saved' };
const allRecords = () => (RECORDS ? [...RECORDS.reports, ...RECORDS.symptoms] : []);
const current = () => allRecords().find((r) => rec.open && r.id === rec.open.id) || null;
const niceError = (e) => ADDABLE_LABELS.reduce((m, [k, l]) => m.split(k).join(l), F.errorText(e));
const ADDABLE_LABELS = F.ADDABLE.map((k) => [k, F.friendly(k)]);

async function loadRecords() {
  try { RECORDS = await api.records(USER); }
  catch (e) {
    const stale = e instanceof TypeError || e.status === 404 || e.status === 405;   // an old script or an old backend: no such call
    $('#recQueue').innerHTML = `<li class="empty">I couldn’t load your records. ${esc(stale ? 'This page or the backend is out of date: restart the backend and press Ctrl+F5.' : F.errorText(e))} <button class="btn sm" id="recRetry">Try again</button></li>`;
    $('#recRetry').onclick = () => loadRecords();
    return;
  }
  if (rec.open && !current()) { rec.open = null; rec.edit = null; }
  renderRecords();
}

function renderRecords() {
  $$('#recFilters [data-f]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.f === rec.filter)));
  const q = rec.q.trim().toLowerCase();
  const list = allRecords().filter((r) => {
    if (rec.filter === 'report' && r.kind !== 'report') return false;
    if (rec.filter === 'symptom' && r.kind !== 'symptom') return false;
    if (rec.filter === 'withdrawn' && !r.withdrawn_at) return false;
    if (!q) return true;
    return [r.name, SRC[r.source], r.source_name, r.date, F.fmtDate(r.date), r.kind, r.status, r.type].filter(Boolean).join(' ').toLowerCase().includes(q);
  }).sort((a, b) => String(b.date).localeCompare(String(a.date)));
  const box = $('#recQueue');
  $('#recCount').textContent = RECORDS ? `${list.length} of ${allRecords().length}` : '';
  if (!RECORDS) { box.innerHTML = '<li class="empty">Loading…</li>'; return; }
  box.innerHTML = list.length ? list.map((r) => `<li><button class="rec-item${r.withdrawn_at ? ' withdrawn' : ''}" data-id="${esc(r.id)}" data-kind="${r.kind}" aria-current="${!!rec.open && rec.open.id === r.id}">
      <span class="top"><b>${esc(r.name)}</b><span class="meta">${esc(F.fmtDate(r.date))}</span></span>
      <span class="chips"><span class="chip ${r.kind === 'report' ? 'sky' : 'watch'}">${r.kind === 'report' ? 'Report' : 'Symptom'}</span><span class="chip">${esc(SRC[r.source] || 'Saved')}</span>${r.kind === 'report' ? `<span class="chip">${r.value_count} value${r.value_count === 1 ? '' : 's'}</span>` : r.severity && r.severity !== 'unknown' ? `<span class="chip">${esc(r.severity)}</span>` : ''}${r.status === 'edited' ? '<span class="chip good">Edited</span>' : ''}${r.withdrawn_at ? '<span class="chip watch">Withdrawn</span>' : ''}</span></button></li>`).join('')
    : `<li class="empty">${allRecords().length ? 'Nothing matches. Try another word or filter.' : 'Nothing saved yet. Type your numbers or upload a report, and it will appear here once you confirm it.'}</li>`;
  $$('#recQueue .rec-item').forEach((b) => (b.onclick = () => { rec.open = { kind: b.dataset.kind, id: b.dataset.id }; rec.edit = null; rec.notice = null; renderRecords(); $('#recDetail').scrollIntoView({ block: 'nearest' }); }));
  renderRecDetail();
}

/** What changed, and (only if she agrees) what the risk check now says. Shown at the top of the record after a change. */
function noticeHtml(n) {
  if (!n) return '';
  const { resp, text } = n, r = n.risk;
  let html = `<div class="panel good"><b>${esc(resp.changed === false ? 'Nothing changed.' : text)}</b>`;
  if (resp.risk_check_suggested && !r && !n.declined) {
    html += `<div>Your records have changed, so your risk level may be out of date. I suggest checking it again with the same fixed rule table. It sends nothing to anyone.</div><div class="rec-actions"><button class="btn pri" data-rr="yes" ${n.checking ? 'disabled' : ''}>Yes, check my risk again</button><button class="btn" data-rr="no" ${n.checking ? 'disabled' : ''}>Not now</button></div>${n.checking ? '<div class="meta">Checking…</div>' : ''}`;
  }
  if (n.declined && !r) html += '<div class="meta">Okay. I won’t check now. A reminder stays at the top of the page.</div>';
  if (r && r.completed) {
    const R = F.riskOf(r.risk_level), elevated = ['HIGH', 'MODERATE'].includes(r.risk_level);
    html += `<div>Risk check after this change: <b>${esc(R.tag[0] + R.tag.slice(1).toLowerCase())} risk</b>${elevated ? ` · ${esc(R.lead)}` : ''}. ${esc(elevated ? R.act : '')}</div>`;
    if (elevated && !waitingForDoctor()) html += '<div><button class="btn sm care" data-ask>Ask a doctor to look at this</button></div>';
  } else if (r && !r.completed) html += `<div class="redtxt"><b>${esc(r.note || 'The risk check could not finish. This is not a low-risk result.')}</b></div>`;
  if (resp.earlier_summary_shared && resp.changed !== false) html += '<div class="meta">A summary you shared with a doctor earlier is not changed or taken back. It shows what you had confirmed at that time.</div>';
  return `${html}</div>`;
}

function renderRecDetail() {
  const box = $('#recDetail'), r = current();
  if (!r) { box.innerHTML = `<div class="empty">${RECORDS && allRecords().length ? 'Choose a record on the left to see it.' : ''}</div>`; return; }
  const withdrawn = !!r.withdrawn_at;
  const head = `<div><h2 style="margin:0">${esc(r.name)}</h2><div class="meta">${r.kind === 'report' ? 'Report dated' : 'Noted on'} ${esc(F.fmtDate(r.date))}${r.saved_at ? ` · saved ${esc(F.fmtDate(r.saved_at))}` : ''}</div></div>`;
  const chips = `<div class="chips"><span class="chip ${r.kind === 'report' ? 'sky' : 'watch'}">${r.kind === 'report' ? 'Report' : 'Symptom'}</span><span class="chip">${esc(SRC[r.source] || 'Saved')}</span>${r.source_name ? `<span class="chip">${esc(r.source_name)}</span>` : ''}${r.status === 'edited' ? '<span class="chip good">Edited by you</span>' : '<span class="chip good">Confirmed by you</span>'}${r.kind === 'report' ? `<span class="chip">${r.reviewed_by_doctor ? 'Reviewed by a doctor' : 'Not yet reviewed by a doctor'}</span>` : ''}${r.kind === 'report' && F.readingQuality(r.reading_confidence) && r.source !== 'typed' ? `<span class="chip sky">${esc(F.readingQuality(r.reading_confidence))}</span>` : ''}</div>`;
  const banner = withdrawn ? `<div class="panel watch"><b>Withdrawn ${esc(F.fmtDate(r.withdrawn_at))}.</b> I no longer use this for risk checks, your chart or my answers. It stays here, and you can restore it.<div><button class="btn sm pri" data-rec="restore">Restore it</button></div></div>` : '';
  let body = '';
  if (r.kind === 'report') {
    if (rec.edit && !withdrawn) body = rec.edit.review ? editReviewHtml(r) : editFormHtml(r);
    else {
      const rows = F.metricRows(r.values);
      body = `<table class="vals">${rows.length ? rows.map((x) => `<tr><td>${esc(x.label)}</td><td>${esc(x.value)}</td></tr>`).join('') : '<tr><td class="empty">No readable values.</td></tr>'}</table>`;
      if (!withdrawn) body += '<div class="rec-actions"><button class="btn pri" data-rec="edit">Correct or add values</button><button class="btn" data-rec="withdraw">Withdraw this report</button></div>';
    }
  } else {
    const sev = ['unknown', 'mild', 'moderate', 'severe'];
    body = `${r.description ? `<div class="meta">What you told me: “${esc(r.description)}”</div>` : ''}<label class="meta" style="display:grid;gap:4px">How bad it was<select class="field" id="recSev" ${withdrawn ? 'disabled' : ''}>${sev.map((s) => `<option value="${s}"${s === (r.severity || 'unknown') ? ' selected' : ''}>${s === 'unknown' ? 'not said' : s}</option>`).join('')}</select></label>`;
    if (!withdrawn) body += '<div class="rec-actions"><button class="btn pri" data-rec="sev">Save severity</button><button class="btn" data-rec="withdraw">Withdraw this symptom</button></div>';
  }
  box.innerHTML = `${noticeHtml(rec.notice)}${head}${chips}${banner}${body}<div class="err" id="recErr" role="alert"></div>`;
  wireRecDetail(r);
}

function editFormHtml(r) {
  return `<div class="meta">Change a number, remove one, or add one. Nothing is saved until you review and confirm.</div>${editorMarkup(rec.edit, r.name)}
    <div class="rec-actions"><button class="btn pri" data-rec="review">Review changes</button><button class="btn" data-rec="cancel">Cancel</button></div>`;
}

/** Old -> new for every change, so she sees exactly what will be saved. */
function diffLines(r) {
  const e = rec.edit, out = [], lab = (k) => F.friendly(k), u = (k) => (F.unitFor(k) ? ` ${F.unitFor(k)}` : '');
  for (const k of F.orderKeys(new Set([...Object.keys(r.values), ...Object.keys(e.values)]))) {
    const was = r.values[k], now = k in e.values ? Number(e.values[k]) : undefined;
    if (was === undefined && now !== undefined) out.push(`Add ${lab(k)}: ${now}${u(k)}`);
    else if (was !== undefined && now === undefined) out.push(`Remove ${lab(k)} (was ${was}${u(k)})`);
    else if (was !== now) out.push(`${lab(k)}: ${was} → ${now}${u(k)}`);
  }
  const date = e.date || r.date;
  if (date !== r.date) out.push(`Report date: ${F.fmtDate(r.date)} → ${F.fmtDate(date)}`);
  if (e.title && e.title !== r.name) out.push(`Report name: ${r.name} → ${e.title}`);
  return out;
}
function editReviewHtml(r) {
  const lines = diffLines(r);
  return `<div class="panel"><b>${lines.length ? 'Save these changes?' : 'Nothing has changed.'}</b>${lines.length ? `<ul style="margin:6px 0 0;padding-left:20px">${lines.map((l) => `<li>${esc(l)}</li>`).join('')}</ul><div class="meta">After saving I will ask whether you want your risk checked again. A summary you shared earlier is not changed.</div>` : ''}
    <div class="rec-actions">${lines.length ? '<button class="btn pri" data-rec="save">Yes, save changes</button>' : ''}<button class="btn" data-rec="back">Back to editing</button></div></div>`;
}

function wireRecDetail(r) {
  const err = (m) => { const x = $('#recErr'); if (x) x.textContent = m || ''; };
  if (rec.edit) wireEditor($('#recDetail'), rec.edit, renderRecDetail);
  $$('#recDetail [data-rr]').forEach((b) => (b.onclick = async () => {              // "your records changed: check the risk again?"
    if (!rec.notice) return;
    if (b.dataset.rr === 'no') { rec.notice.declined = true; renderRecDetail(); return; }
    rec.notice.checking = true; renderRecDetail();
    try { rec.notice.risk = (await api.assessRisk(USER)).risk; } catch (e) { rec.notice.risk = { completed: false, note: F.errorText(e) }; }
    rec.notice.checking = false; await refresh(); renderRecDetail();
  }));
  const act = {
    edit: () => { rec.notice = null; rec.edit = { values: { ...r.values }, title: r.name === 'Numbers I typed' ? '' : r.name, date: String(r.date).slice(0, 10), review: false }; renderRecDetail(); },
    cancel: () => { rec.edit = null; renderRecDetail(); },
    back: () => { rec.edit.review = false; renderRecDetail(); },
    review: () => {
      for (const [k, v] of Object.entries(rec.edit.values)) if (v === '' || !Number.isFinite(Number(v))) { err(`Please enter a number for ${F.friendly(k)}.`); return; }
      rec.edit.review = true; renderRecDetail();
    },
    save: async () => {
      const values = Object.fromEntries(Object.entries(rec.edit.values).map(([k, v]) => [k, Number(v)]));
      const body = { values, report_date: rec.edit.date || undefined };
      if (rec.edit.title && rec.edit.title !== r.name) body.title = rec.edit.title;
      try { const resp = await api.correctReport(USER, r.id, body); rec.notice = { resp, text: 'Saved your correction.' }; rec.edit = null; await refresh(); await loadRecords(); }
      catch (e) { rec.edit.review = false; renderRecDetail(); err(niceError(e)); }
    },
    sev: async () => {
      try { const resp = await api.correctSymptom(USER, r.id, $('#recSev').value); rec.notice = { resp, text: 'Saved.' }; await refresh(); await loadRecords(); }
      catch (e) { err(niceError(e)); }
    },
    withdraw: () => {
      openSheet(`<h2 id="sheetT">Withdraw this ${r.kind}?</h2><div>I will stop using “${esc(r.name)}” for your risk checks, your charts and my answers. It stays in My records, and you can restore it any time.</div><div class="meta">A summary you already shared with a doctor can’t be taken back. If this was the reason for a high risk, your risk level may go down.</div><div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn care" id="wYes">Yes, withdraw</button><button class="btn" id="wNo">Keep it</button></div><div class="meta" id="wErr"></div>`);
      $('#wNo').onclick = closeSheet;
      $('#wYes').onclick = async () => {
        try { const resp = await api.withdraw(USER, r.kind, r.id); closeSheet(); rec.notice = { resp, text: 'Withdrawn. I no longer use it.' }; await refresh(); await loadRecords(); }
        catch (e) { $('#wErr').textContent = niceError(e); }
      };
    },
    restore: async () => {
      try { const resp = await api.restore(USER, r.kind, r.id); rec.notice = { resp, text: 'Restored. I use it again.' }; await refresh(); await loadRecords(); }
      catch (e) { err(niceError(e)); }
    },
  };
  $$('#recDetail [data-rec]').forEach((b) => (b.onclick = async () => { b.disabled = true; try { await act[b.dataset.rec](); } finally { b.disabled = false; } }));
}

// ---- doctor replies arrive later: poll while something is waiting ----
/** Show each doctor reply in the chat once, also one that arrived while she was on another page. */
function announceReplies(handoffs) {
  for (const h of handoffs) if (h.status === 'replied' && h.reply && !announced.has(h.handoff_id)) {
    markAnnounced(h.handoff_id);
    say(`<div class="bubble"><b>A doctor replied to your summary.</b></div>${replyCard(h.reply, 'Short note, not a diagnosis. Also in My journey.')}`);
  }
}

async function pollHandoffs() {
  if (!HO.some((h) => h.status === 'pending')) return;
  try {
    const { handoffs } = await api.handoffs(USER);
    announceReplies(handoffs);
    HO = handoffs; renderHandoffState(); renderTimeline();
  } catch { /* try again next time */ }
}

// =====================================================================================================
// Home page and wiring
// =====================================================================================================
const STEPS = [
  { n: 1, t: 'Record', c: 's1', a: ['Agent 2 · Health Record', 'Agent 1 · Orchestrator'], li: ['Share a report as a PDF or photo. I read the text on it.', 'Tell me how you feel and I note your symptoms.', 'Check the results. <b>Nothing is saved until you say yes.</b>'], go: ['Try it', 'sample'] },
  { n: 2, t: 'Ask', c: 's2', a: ['Agent 3 · Consultant'], li: ['Ask in your own words, like “my blood test looks abnormal, should I worry?”', 'Answers come from 10 trusted guideline sources, with numbered references.', 'I use your week, allergies and confirmed results to pick what matters.'], go: ['Try it', 'ask'] },
  { n: 3, t: 'Track', c: 's3', a: ['Agent 2 · Health Record'], li: ['Reports, symptoms and your questions on one timeline.', 'A blood pressure chart built from the reports you saved.'], go: ['See my journey', 'journey'] },
  { n: 4, t: 'Watch', c: 's4', a: ['Agent 4 · Risk Assessment', 'Agent 5 · Governance'], li: ['After every saved report or symptom I run a rule-based check.', 'Symptoms you mention in chat are checked too, without being saved.', 'You get plain next steps, never a diagnosis.'], go: ['Try it', 'bleed'] },
  { n: 5, t: 'Follow up', c: 's5', a: ['Agent 4 · Risk Assessment', 'Agent 5 · Governance'], li: ['High-risk cases are flagged for human review.', 'If the check shows Moderate or High risk, I offer to send a short summary to a doctor, and send it only if you say yes. Their reply shows up here.', 'Hand-off goes to a simulated clinician inbox: <b>no real doctor is contacted.</b> Every step is logged for review.'], go: ['See my choices', 'profile'] },
];
function buildHome() {
  $('#journey').innerHTML = STEPS.map((s) => `<article class="card step ${s.c}"><div class="head"><span class="num">${s.n}</span><h3>${s.t}</h3></div><div class="art">${art[s.n]}</div><ul>${s.li.map((x) => `<li>${x}</li>`).join('')}</ul><div class="agents">${s.a.map((x) => `<span class="agent">${x}</span>`).join('')}</div><button class="btn sm go" data-j="${s.go[1]}">${s.go[0]}</button></article>`).join('');
  $$('[data-j]').forEach((b) => (b.onclick = () => { const j = b.dataset.j; if (j === 'sample') uploadSample(); else if (j === 'ask') send(QUICK[0]); else if (j === 'bleed') send(QUICK[1]); else go(j); }));
}

function wire() {
  $('#brand').innerHTML = `${pip('wave')}ReproJourney`; $('#pipTop').innerHTML = pip('happy'); $('#pipTop svg').classList.add('pipface'); $('#pipBig').innerHTML = pip('wave'); $('#pipBig svg').classList.add('pipbig');
  $$('[data-v]').forEach((b) => (b.onclick = () => { flowFrom = null; go(b.dataset.v); }));
  $$('[data-go]').forEach((b) => (b.onclick = () => go(b.dataset.go)));
  $('#stripBtn').onclick = () => go('chat');
  $('#recSearch').oninput = (e) => { rec.q = e.target.value; renderRecords(); };
  $$('#recFilters [data-f]').forEach((b) => (b.onclick = () => { rec.filter = b.dataset.f; renderRecords(); }));
  $('#recType').onclick = () => { flowFrom = 'records'; typeNumbers(); };
  $('#recUpload').onclick = () => { flowFrom = 'records'; $('#file').click(); };
  $('#staleBtn').onclick = () => { go('chat'); runRiskCheck(); };
  document.addEventListener('click', (e) => { if (e.target.closest('[data-back-records]')) go('records'); });
  document.addEventListener('click', (e) => { const b = e.target.closest('[data-ask]'); if (b) { b.disabled = true; askDoctor().finally(() => { b.disabled = false; }); } });
  $('#form').onsubmit = (e) => { e.preventDefault(); const v = $('#msg').value.trim(); if (!v) return; $('#msg').value = ''; send(v); };
  $('#attach').onclick = () => { flowFrom = null; $('#file').click(); };
  $('#file').onchange = (e) => { const f = e.target.files[0]; e.target.value = ''; uploadFile(f); };
  $('#homeSample').onclick = uploadSample;
  $('#typeNums').onclick = typeNumbers;
  $('#veil').onclick = (e) => { if (e.target.id === 'veil') closeSheet(); };
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeSheet(); });
  $('#demoBtn').onclick = () => { const p = $('#pop'); p.hidden = !p.hidden; $('#demoBtn').setAttribute('aria-expanded', String(!p.hidden)); };
  $('#dSample').onclick = () => { $('#pop').hidden = true; uploadSample(); };
  $('#dAsk').onclick = () => { $('#pop').hidden = true; send(QUICK[0]); };
  $('#dBleed').onclick = () => { $('#pop').hidden = true; send(QUICK[1]); };
  $('#dPhoto').onclick = () => { $('#pop').hidden = true; uploadSample('photo'); };
  $('#dCbc').onclick = () => { $('#pop').hidden = true; uploadSample('cbc'); };
  $('#dVisit').onclick = () => { $('#pop').hidden = true; uploadSample('visit'); };
  $('#dType').onclick = () => { $('#pop').hidden = true; typeNumbers(); };
  $('#logout').onclick = async () => { try { await fetch('/auth/logout', { method: 'POST' }); } catch { /* the cookie is cleared on the next visit anyway */ } location.href = WELCOME; };
  $('#theme').onclick = () => { const r = document.documentElement; const dark = r.dataset.theme ? r.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme:dark)').matches; r.dataset.theme = dark ? 'light' : 'dark'; };
}

function clearChat() {
  openSheet('<h2 id="sheetT">Clear this conversation?</h2><div>This removes the messages from this browser only. Your saved records, your risk status and the doctor’s replies in My journey are not affected.</div><div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn care" id="ccYes">Yes, clear it</button><button class="btn" id="ccNo">Keep it</button></div>');
  $('#ccNo').onclick = closeSheet;
  $('#ccYes').onclick = () => { try { localStorage.removeItem(CHAT_KEY); } catch { /* ignore */ } $('#feed').innerHTML = ''; say(GREETING, 'happy', false); closeSheet(); toast('Conversation cleared'); };
}

async function start() {
  wire(); buildHome();
  const ok = await refresh();
  const name = S?.profile?.display_name;
  $('#helloTitle').textContent = name ? `Hi ${name}, I’m Pip. I’ll walk through your pregnancy with you.` : 'Hi, I’m Pip. I’ll walk through your pregnancy with you.';
  const earlier = chatLog();
  if (earlier.length) replayChat(earlier); else say(GREETING, 'happy', false);
  if (ok) {
    announceReplies(HO);                                                   // a reply that came while she was away
    if (PENDING.length) proposalCard(PENDING, 'You have changes waiting for your OK. Nothing is saved yet.');
    quick(QUICK);
  }
  $('#clearChat').onclick = clearChat;
  setInterval(pollHandoffs, 25000);
}
start();
