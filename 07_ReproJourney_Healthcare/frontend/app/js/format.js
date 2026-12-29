// Pure helpers: escaping, plain-language labels, units, risk wording, chat-reply parsing. No DOM, no network.
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// ---- risk wording: mirrors Agent 4's four levels and its fixed templates ----
export const RISK = {
  HIGH: { tag: 'HIGH', lead: 'Seek medical care soon', act: 'Contact your obstetrician or go to the hospital for assessment soon.', color: 'var(--care-ink)' },
  MODERATE: { tag: 'MODERATE', lead: 'Keep a close watch', act: 'Book a follow-up as advised and keep recording how your symptoms change.', color: 'var(--butter-ink)' },
  LOW: { tag: 'LOW', lead: 'Nothing needing action', act: 'Keep to your routine check-ups and tell me about new symptoms.', color: 'var(--mint-ink)' },
  UNKNOWN: { tag: 'UNKNOWN', lead: 'Not enough information yet', act: 'Share a report or tell me how you feel so I can check again.', color: 'var(--muted)' },
};
export const riskOf = (level) => RISK[level] || RISK.UNKNOWN;

// ---- units and labels for extracted report values ----
const KEY_UNITS = { systolic_bp: 'mmHg', diastolic_bp: 'mmHg', fasting_glucose: 'mmol/L', fetal_heart_rate: 'bpm' };
const SUFFIX_UNITS = [['_g_dl', 'g/dL'], ['_mg_dl', 'mg/dL'], ['_mmol_l', 'mmol/L'], ['_k_ul', '×10³/µL'], ['_million_ul', '×10⁶/µL'],
  ['_u_l', 'U/L'], ['_miu_l', 'mIU/L'], ['_ng_dl', 'ng/dL'], ['_pct', '%'], ['_mm', 'mm'], ['_fl', 'fL'], ['_pg', 'pg'], ['_cm', 'cm'], ['_kg', 'kg'], ['_g', 'g']];
const LABEL_OVERRIDES = { fasting_glucose: 'Fasting blood sugar', systolic_bp: 'Blood pressure (top number)', diastolic_bp: 'Blood pressure (bottom number)',
  fetal_heart_rate: 'Baby’s heartbeat', fetal_count: 'Number of babies', estimated_fetal_weight_g: 'Estimated baby weight', hemoglobin: 'Hemoglobin',
  hemoglobin_g_dl: 'Hemoglobin', hematocrit_pct: 'Hematocrit', wbc_k_ul: 'White blood cells', rbc_million_ul: 'Red blood cells',
  platelet_count_k_ul: 'Platelet count', mcv_fl: 'MCV (average red cell size)', mch_pg: 'MCH (hemoglobin per red cell)',
  mchc_g_dl: 'MCHC (hemoglobin concentration)', rdw_cv_pct: 'RDW-CV (red cell size variation)', plateletcrit_pct: 'Plateletcrit (PCT)',
  mpv_fl: 'MPV (average platelet size)', pdw_pct: 'PDW (platelet size variation)',
  neutrophil_pct: 'Neutrophils %', lymphocyte_pct: 'Lymphocytes %', monocyte_pct: 'Monocytes %', eosinophil_pct: 'Eosinophils %', basophil_pct: 'Basophils %',
  neutrophil_abs_k_ul: 'Neutrophils (absolute)', lymphocyte_abs_k_ul: 'Lymphocytes (absolute)', monocyte_abs_k_ul: 'Monocytes (absolute)',
  eosinophil_abs_k_ul: 'Eosinophils (absolute)', basophil_abs_k_ul: 'Basophils (absolute)',
  maternal_weight_kg: 'Your weight', fundal_height_cm: 'Fundal height (belly measurement)', hba1c_pct: 'HbA1c', tsh_miu_l: 'TSH', free_t4_ng_dl: 'Free T4',
  creatinine_mg_dl: 'Creatinine', alt_u_l: 'ALT', ast_u_l: 'AST' };
// The order a report is shown in: the readings that drive the risk check first, then the blood count as a lab prints it.
const ORDER = ['fasting_glucose', 'hemoglobin_g_dl', 'hematocrit_pct', 'rbc_million_ul', 'mcv_fl', 'mch_pg', 'mchc_g_dl', 'rdw_cv_pct',
  'wbc_k_ul', 'neutrophil_pct', 'lymphocyte_pct', 'monocyte_pct', 'eosinophil_pct', 'basophil_pct',
  'neutrophil_abs_k_ul', 'lymphocyte_abs_k_ul', 'monocyte_abs_k_ul', 'eosinophil_abs_k_ul', 'basophil_abs_k_ul',
  'platelet_count_k_ul', 'plateletcrit_pct', 'mpv_fl', 'pdw_pct', 'fetal_heart_rate', 'maternal_weight_kg', 'fundal_height_cm'];
const SKIP = new Set(['report_date', 'hospital_name', 'gestational_week', 'gestational_day']);

export function unitFor(key) {
  if (KEY_UNITS[key]) return KEY_UNITS[key];
  const hit = SUFFIX_UNITS.find(([s]) => key.endsWith(s));
  return hit ? hit[1] : null;
}
export function friendly(key) {
  if (LABEL_OVERRIDES[key]) return LABEL_OVERRIDES[key];
  let k = key.replace(/_unit_(unknown|unsupported)$/, '');
  const hit = SUFFIX_UNITS.find(([s]) => k.endsWith(s));
  if (hit) k = k.slice(0, -hit[0].length);
  k = k.replace(/_/g, ' ').trim();
  return LABEL_OVERRIDES[k.replace(/ /g, '_')] || k.charAt(0).toUpperCase() + k.slice(1);
}

/** Keys in the order a report is shown (known ones first, in lab order; unknown ones last). */
export const orderKeys = (keys) => [...keys].sort((a, b) => rankOf(a) - rankOf(b));
const rankOf = (k) => { const i = ORDER.indexOf(k.replace(/_unit_(unknown|unsupported)$/, '')); return i < 0 ? ORDER.length : i; };
/** Values a person may add to a report by hand (same names the reader uses). */
export const ADDABLE = ['systolic_bp', 'diastolic_bp', ...ORDER.filter((k) => k !== 'fetal_heart_rate'), 'fetal_heart_rate', 'hba1c_pct', 'tsh_miu_l',
  'free_t4_ng_dl', 'creatinine_mg_dl', 'alt_u_l', 'ast_u_l'];

/** extracted_data -> [{label, value}] in plain language. Units are never guessed. */
export function metricRows(data) {
  const d = data || {};
  const rows = [];
  const num = (v) => typeof v === 'number' && Number.isFinite(v);
  if (num(d.systolic_bp) && num(d.diastolic_bp)) rows.push({ label: 'Blood pressure', value: `${d.systolic_bp} / ${d.diastolic_bp} mmHg` });
  const rank = (k) => { const i = ORDER.indexOf(k.replace(/_unit_(unknown|unsupported)$/, '')); return i < 0 ? ORDER.length : i; };
  for (const [key, value] of Object.entries(d).sort((a, b) => rank(a[0]) - rank(b[0]))) {
    if (SKIP.has(key) || value === null || typeof value === 'boolean' || typeof value === 'object') continue;
    if (['systolic_bp', 'diastolic_bp'].includes(key) && num(d.systolic_bp) && num(d.diastolic_bp)) continue;
    if (key.endsWith('_unit_unknown')) rows.push({ label: friendly(key), value: `${value} (unit not stated)` });
    else if (key.endsWith('_unit_unsupported')) rows.push({ label: friendly(key), value: `${value} (unit not supported)` });
    else if (typeof value === 'string') continue;
    else { const u = unitFor(key); rows.push({ label: friendly(key), value: u ? `${value} ${u}` : `${value} (unit not stated)` }); }
  }
  return rows;
}

// ---- dates and weeks ----
export const fmtDate = (iso) => (iso ? new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' }) : '');
export const fmtDateTime = (iso) => (iso ? new Date(iso).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '');
/** Gestational week at a date, from the due date (40 weeks); null if unknown. */
export function weekAt(dateIso, dueIso) {
  if (!dateIso || !dueIso) return null;
  const w = 40 - (new Date(dueIso) - new Date(dateIso)) / (7 * 86400000);
  return Math.max(0, Math.round(w));
}

// ---- reading chat / agent replies ----
/** Split "answer\n\n---\nSources:\n[1] ..." into text + sources; drop a leading risk notice already shown separately. */
export function splitAnswer(summary, safetyNoticeText) {
  let text = String(summary || '');
  if (safetyNoticeText && text.startsWith(safetyNoticeText)) text = text.slice(safetyNoticeText.length).replace(/^\s+/, '');
  const m = text.match(/\n-{3,}\s*\nSources:\s*\n([\s\S]*)$/);
  const sources = m ? m[1].split('\n').map((l) => l.trim()).filter(Boolean) : [];
  if (m) text = text.slice(0, m.index).trim();
  return { text, sources };
}
export const citeHtml = (text) => esc(text).replace(/\[(\d+)\]/g, '<span class="cite">$1</span>');

/** Pull pending proposals (Agent 2 evidence items) out of any reply shape. */
export function proposalsOf(reply) {
  const direct = (reply.evidence || []).filter((e) => e && e.pending_id);
  const merged = reply.merged_pending_changes || [];
  return [...direct, ...merged];
}
/** Group proposals into confirm cards: a report (+ related updates) or a symptom. */
export function describeProposal(p) {
  const v = p.new_value || {};
  if (p.target_table === 'reports') return { kind: 'report', title: 'a report', rows: metricRows(v.extracted_data), date: v.report_date, quality: v.ocr_confidence, edited: !!v.user_edited, name: v.report_title || null };
  if (p.target_table === 'symptoms') return { kind: 'symptom', title: 'a symptom', rows: [{ label: 'What you felt', value: String(v.symptom || '').replace(/_/g, ' ') }, { label: 'How bad', value: v.severity && v.severity !== 'unknown' ? v.severity : 'not said' }] };
  return { kind: 'change', title: 'a change', rows: [{ label: `${friendly(p.target_field || p.target_table)}`, value: `${p.old_value ?? '—'} → ${typeof p.new_value === 'object' ? JSON.stringify(p.new_value) : p.new_value}` }] };
}
/** Plain words for how clearly a report was read (never a raw score). */
export const readingQuality = (c) => (c == null ? null : c >= 0.85 ? 'I could read this clearly' : c >= 0.7 ? 'Mostly clear, please double-check' : 'Please check these numbers carefully');

export function errorText(e) {
  if (e.status === 0) return e.message;
  const map = { state_unavailable: 'Your records could not be read, so nothing was changed.', consent_denied: 'Sharing with a doctor is off in your choices, so nothing was sent.',
    consent_pending: 'Sharing with a doctor has not been set up in your choices, so nothing was sent.', not_high_risk: 'A summary can be shared when the current risk is high.',
    no_assessment: 'There is no risk check to share yet.', gateway_failed: 'The summary was saved but could not be delivered. Please try again.' };
  return map[e.code] || e.message || 'Something went wrong. Please try again.';
}
