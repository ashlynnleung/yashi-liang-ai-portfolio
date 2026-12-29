// Thin client for the ReproJourney backend (same origin). Every call returns parsed JSON or throws ApiError.
export class ApiError extends Error {
  constructor(status, detail) {
    super(typeof detail === 'string' ? detail : (detail && detail.message) || `HTTP ${status}`);
    this.status = status;
    this.code = detail && detail.code;
    this.detail = detail;
  }
}

async function request(path, { method = 'GET', json, form } = {}) {
  const init = { method, headers: {} };
  if (json !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(json); }
  if (form) init.body = form;
  let res;
  try { res = await fetch(path, init); }
  catch { throw new ApiError(0, 'Could not reach the server. Is the backend running?'); }
  let data = null;
  try { data = await res.json(); } catch { /* empty or non-JSON body */ }
  if (res.status === 401 && path.split('/')[1] !== 'auth') { location.replace(`${location.origin}/portal/`); await new Promise(() => {}); }   // the login ran out: back to the welcome page
  if (!res.ok) throw new ApiError(res.status, data && data.detail !== undefined ? data.detail : data);
  return data;
}

export const api = {
  state: (u) => request(`/users/${u}/state`),
  pending: (u) => request(`/pending/${u}`),
  handoffs: (u) => request(`/users/${u}/handoffs`),
  share: (u) => request(`/users/${u}/handoff`, { method: 'POST' }),
  editPending: (u, pendingId, body) => request(`/pending/${u}/${pendingId}`, { method: 'PUT', json: body }),
  records: (u) => request(`/users/${u}/records`),
  correctReport: (u, id, body) => request(`/users/${u}/records/reports/${id}`, { method: 'PUT', json: body }),
  correctSymptom: (u, id, severity) => request(`/users/${u}/records/symptoms/${id}`, { method: 'PUT', json: { severity } }),
  withdraw: (u, kind, id) => request(`/users/${u}/records/${kind}/${id}/withdraw`, { method: 'POST' }),
  restore: (u, kind, id) => request(`/users/${u}/records/${kind}/${id}/restore`, { method: 'POST' }),
  setConsent: (u, allow) => request(`/users/${u}/consent`, { method: 'PUT', json: { allow_external_escalation: allow } }),
  chat: (u, message, session_id) => request('/chat', { method: 'POST', json: { user_id: u, message, session_id } }),
  upload: (u, session_id, file) => {
    const f = new FormData();
    f.append('user_id', u); f.append('session_id', session_id); f.append('file', file, file.name);
    return request('/upload', { method: 'POST', form: f });
  },
  confirm: (u, ids, assess = true) => request('/confirm', { method: 'POST', json: { user_id: u, confirm_target: { pending_ids: ids }, assess_risk: assess } }),
  interpret: (u, reportIds, symptomIds) => request(`/users/${u}/interpret`, { method: 'POST', json: { report_ids: reportIds, symptom_ids: symptomIds } }),
  assessRisk: (u) => request(`/users/${u}/risk/assess`, { method: 'POST' }),
  riskStatus: (u) => request(`/users/${u}/risk/status`),
  reject: (u, ids) => request('/reject', { method: 'POST', json: { user_id: u, confirm_target: { pending_ids: ids } } }),
  cancel: (u, ids) => request('/cancel', { method: 'POST', json: { user_id: u, confirm_target: { pending_ids: ids } } }),
  editProfile: (u, session_id, table, recordId, field, value) => request('/profile/edit', {
    method: 'POST',
    json: { user_id: u, target_table: table, target_record_id: recordId, target_field: field, new_value: value, session_id },
  }),
};
