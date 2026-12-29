// Shared by every page. Asks the server whether quick access (DEMO_AUTOLOGIN) is on (opt-in, this computer only).
// When it is: a thin "quick access is on" bar (no links: each role has its own address and never links to the others),
// and a one-click sign-in on the clinician/auditor login cards. When it is off: this file does nothing visible.
const ROLE = document.body.dataset.role || '';
const KEYS = { clinician: { token: 'rj_clinician_token', name: 'rj_clinician_name', defaultName: 'Dr Lim (preset profile)' }, auditor: { token: 'rj_auditor_token' } };

async function status() {
  try { const r = await fetch('/demo/status'); return r.ok && (await r.json()).enabled === true; } catch { return false; }
}

function bar() {
  const style = document.createElement('style');
  style.textContent = `.demobar{display:flex;gap:6px;align-items:center;flex-wrap:wrap;padding:6px 14px;background:#2b2150;color:#fff;font:600 12.5px/1.4 system-ui,sans-serif}
.demobar b{letter-spacing:.06em;font-size:11px;background:#ffd66b;color:#2b2150;border-radius:999px;padding:2px 9px;margin-right:6px}
.demobar .note{margin-left:auto;opacity:.8;font-weight:400}
.demo-signin{margin-top:6px;border:0;border-radius:8px;padding:10px 14px;font:700 14px system-ui,sans-serif;background:#ffd66b;color:#2b2150;cursor:pointer}`;
  document.head.append(style);
  const el = document.createElement('div');
  el.className = 'demobar'; el.setAttribute('role', 'note'); el.setAttribute('aria-label', 'Quick access notice');
  el.innerHTML = '<b>QUICK ACCESS</b><span class="note">This computer only. Turn it off before sharing the app.</span>';
  document.body.prepend(el);
}

function oneClickSignIn() {
  const keys = KEYS[ROLE];
  const login = document.getElementById('login');
  if (!keys || !login) return;
  const label = ROLE === 'auditor' ? 'Sign in with the preset auditor profile' : 'Sign in with the preset clinician profile';
  const add = () => {
    if (login.hidden || login.querySelector('.demo-signin')) return;
    const btn = document.createElement('button');
    btn.type = 'button'; btn.className = 'demo-signin'; btn.textContent = label;
    btn.onclick = async () => {
      btn.disabled = true; btn.textContent = 'Signing in…';
      try {
        const r = await fetch('/demo/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ role: ROLE }) });
        const data = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
        sessionStorage.setItem(keys.token, data.token);
        if (keys.name && !sessionStorage.getItem(keys.name)) sessionStorage.setItem(keys.name, keys.defaultName);
        location.reload();
      } catch (e) { btn.disabled = false; btn.textContent = label; const err = login.querySelector('.err'); if (err) err.textContent = `Sign-in failed: ${e.message}`; }
    };
    login.append(btn);
  };
  add();
  new MutationObserver(add).observe(login, { attributes: true, attributeFilter: ['hidden'] });
}

if (await status()) { bar(); oneClickSignIn(); }
