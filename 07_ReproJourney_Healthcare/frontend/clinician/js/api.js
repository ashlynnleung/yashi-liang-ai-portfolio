// Clinician API client. The bearer token lives in sessionStorage only (cleared when the tab closes).
export class ApiError extends Error {
  constructor(status, detail) {
    super(typeof detail === 'string' ? detail : (detail && detail.message) || `HTTP ${status}`);
    this.status = status; this.code = detail && detail.code;
  }
}
const KEY = 'rj_clinician_token';
export const token = {
  get: () => { try { return sessionStorage.getItem(KEY) || ''; } catch { return ''; } },
  set: (t) => { try { sessionStorage.setItem(KEY, t); } catch { /* ignore */ } },
  clear: () => { try { sessionStorage.removeItem(KEY); } catch { /* ignore */ } },
};

async function request(path, { method = 'GET', json, raw } = {}) {
  const headers = { Authorization: `Bearer ${token.get()}` };
  const init = { method, headers };
  if (json !== undefined) { headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(json); }
  let res;
  try { res = await fetch(path, init); } catch { throw new ApiError(0, 'Could not reach the server. Is the backend running?'); }
  let data = null;
  try { data = await res.json(); } catch { /* no body */ }
  if (!res.ok) throw new ApiError(res.status, data && data.detail !== undefined ? data.detail : data);
  return raw ? res : data;
}

export const api = {
  queue: () => request('/clinician/handoffs?limit=200'),
  detail: (id) => request(`/clinician/handoffs/${id}`),
  fhir: (id) => request(`/clinician/handoffs/${id}/fhir`),
  reply: (id, reviewer_id, note) => request(`/clinician/handoffs/${id}/reply`, { method: 'POST', json: { reviewer_id, note } }),
};
