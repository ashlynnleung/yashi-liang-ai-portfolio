// Auditor API client (read-only). The bearer token lives in sessionStorage only.
export class ApiError extends Error {
  constructor(status, detail) {
    super(typeof detail === 'string' ? detail : (detail && detail.message) || `HTTP ${status}`);
    this.status = status; this.code = detail && detail.code;
  }
}
const KEY = 'rj_auditor_token';
export const token = {
  get: () => { try { return sessionStorage.getItem(KEY) || ''; } catch { return ''; } },
  set: (t) => { try { sessionStorage.setItem(KEY, t); } catch { /* ignore */ } },
  clear: () => { try { sessionStorage.removeItem(KEY); } catch { /* ignore */ } },
};

async function get(path, params) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) if (v !== undefined && v !== null && v !== '') q.set(k, v);
  const url = q.toString() ? `${path}?${q}` : path;
  let res;
  try { res = await fetch(url, { headers: { Authorization: `Bearer ${token.get()}` } }); }
  catch { throw new ApiError(0, 'Could not reach the server. Is the backend running?'); }
  let data = null;
  try { data = await res.json(); } catch { /* no body */ }
  if (!res.ok) throw new ApiError(res.status, data && data.detail !== undefined ? data.detail : data);
  return data;
}

// Every audit read is itself written to the audit log, so the page reads on demand (no fast polling).
export const api = {
  events: (f) => get('/audit/events', f),
  stats: (f) => get('/audit/stats', f),
  integrity: () => get('/audit/integrity'),
  consents: () => get('/audit/consents'),
  trace: (requestId) => get(`/audit/requests/${encodeURIComponent(requestId)}`),
};
