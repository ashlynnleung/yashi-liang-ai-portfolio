// Welcome page of the patient site: create a profile, log in, or (quick access only) use a sample profile.
// Nothing of the app (Home, Chat, My journey, My records, My profile) is shown before someone is signed in; after that we go to /app/.
import { pip } from '/app/js/pip.js';

const $ = (s) => document.querySelector(s);
const APP = '/app/';
$('#brand').innerHTML = `${pip('wave')}ReproJourney`;
$('#pipBig').innerHTML = pip('wave'); $('#pipBig svg').classList.add('pipbig');
$('#theme').onclick = () => { const r = document.documentElement; const d = r.dataset.theme ? r.dataset.theme === 'dark' : matchMedia('(prefers-color-scheme:dark)').matches; r.dataset.theme = d ? 'light' : 'dark'; };

async function post(path, body) {
  let res;
  try { res = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) }); }
  catch { throw new Error('Could not reach the server. Is the backend running?'); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    if (Array.isArray(d)) throw new Error('Some of the details look wrong. Please check the form.');      // schema errors from the server
    throw new Error(typeof d === 'string' ? d : (d && d.message) || `Something went wrong (HTTP ${res.status}).`);
  }
  return data;
}
const busy = (btn, on, label) => { btn.disabled = on; if (label) btn.textContent = label; };

// ---- already signed in on this browser? ----
const me = await fetch('/auth/me').then((r) => (r.ok ? r.json() : null)).catch(() => null);
if (me) {
  $('#again').hidden = false;
  $('#againTxt').textContent = `You are signed in as ${me.display_name}.`;
  $('#againGo').textContent = `Continue as ${me.display_name}`;
  $('#againOut').onclick = async () => { await fetch('/auth/logout', { method: 'POST' }).catch(() => {}); location.reload(); };
}

// ---- samples are offered only when the server says so (quick access, this computer) ----
const opts = await fetch('/auth/options').then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
if (opts.samples) {
  $('#samples').hidden = false;
  $('#sampleGo').onclick = async () => {
    const btn = $('#sampleGo'), err = $('#errSample'); err.textContent = '';
    busy(btn, true, 'Preparing a sample patient…');
    try {
      const made = await post('/auth/sample', { sharing: true });          // creates the patient with the default login and signs in
      show('in');
      const f = $('#fIn'); f.elements.email.value = made.email; f.elements.password.value = made.password;      // shown filling in, then a real login
      $('#demoEmail').textContent = made.email; $('#demoPw').textContent = made.password;
      await wait(900);
      await post('/auth/login', { email: made.email, password: made.password });
      location.href = APP;
    } catch (e) { err.textContent = e.message; busy(btn, false, 'Use a sample profile'); }
  };
}

// ---- one entrance: log in; "sign up" goes on to the create-profile page ----
function show(which) {
  const isNew = which === 'new';
  $('#viewNew').hidden = !isNew; $('#viewIn').hidden = isNew;
  window.scrollTo(0, 0);
}
$('#toNew').onclick = () => show('new');
$('#toIn').onclick = () => show('in');

// ---- allergy rows ----
function addAllergy() {
  const box = $('#allergies');
  if (box.children.length >= 5) return;
  const row = document.createElement('div');
  row.className = 'arow';
  row.innerHTML = `<input class="field" data-k="allergen" placeholder="e.g. Penicillin" maxlength="100" aria-label="Allergen">
    <select class="field" data-k="allergen_type" aria-label="Kind"><option value="drug">Medicine</option><option value="food">Food</option><option value="other">Other</option></select>
    <select class="field" data-k="reaction_severity" aria-label="How strong"><option value="unknown">Strength unknown</option><option value="mild">Mild</option><option value="moderate">Moderate</option><option value="severe">Severe</option></select>
    <button type="button" class="btn sm" aria-label="Remove this allergy">Remove</button>`;
  row.querySelector('button').onclick = () => { row.remove(); $('#addAllergy').hidden = false; };
  box.append(row);
  $('#addAllergy').hidden = box.children.length >= 5;
}
$('#addAllergy').onclick = addAllergy;

// ---- create a profile ----
const num = (v) => (v === '' || v == null ? null : Number(v));
$('#fNew').onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target, v = (n) => f.elements[n].value.trim();
  const err = $('#errNew'); err.textContent = '';
  if (!v('email') || !v('password') || !v('display_name') || !v('age') || !v('height_cm') || !v('weight_kg')) { err.textContent = 'Please fill in your email, password, name, age, height and weight.'; return; }
  if (!v('gestational_week') && !v('due_date')) { err.textContent = 'Please tell us how many weeks pregnant you are, or your expected due date.'; return; }
  const allergies = [...$('#allergies').children].map((r) => ({
    allergen: r.querySelector('[data-k=allergen]').value.trim(), allergen_type: r.querySelector('[data-k=allergen_type]').value, reaction_severity: r.querySelector('[data-k=reaction_severity]').value,
  })).filter((a) => a.allergen);
  busy($('#goNew'), true, 'Creating…');
  try {
    await post('/auth/register', {
      email: v('email'), password: f.elements.password.value, display_name: v('display_name'), age: num(v('age')), height_cm: num(v('height_cm')), weight_kg: num(v('weight_kg')),
      gestational_week: v('due_date') ? null : num(v('gestational_week')), due_date: v('due_date') || null, gravida: num(v('gravida')), para: num(v('para')),
      allergies, allow_external_escalation: f.elements.share.checked,
    });
    location.href = APP;
  } catch (x) { err.textContent = x.message; busy($('#goNew'), false, 'Create my profile'); }
};

// ---- log in ----
$('#fIn').onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target, err = $('#errIn'); err.textContent = '';
  busy($('#goIn'), true, 'Logging in…');
  try { await post('/auth/login', { email: f.elements.email.value.trim(), password: f.elements.password.value }); location.href = APP; }
  catch (x) { err.textContent = x.message; busy($('#goIn'), false, 'Log in'); }
};
