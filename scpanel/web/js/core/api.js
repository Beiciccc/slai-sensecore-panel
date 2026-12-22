/* Talking to the panel's own backend on this computer: the token, requests and what their errors mean. */

/* The token goes in the X-SCPanel-Token header. The backend only writes it into the page when the request for the page
 * carried it, so it is kept in localStorage (per origin, which includes the port) for reloads that only have the cookie. */
const TOKEN_KEY = 'scpanel_token';

function stored() {
  try { return window.localStorage.getItem(TOKEN_KEY) || ''; } catch (e) { return ''; }
}

function readToken() {
  const meta = document.querySelector('meta[name="scpanel-token"]');
  const given = meta ? meta.getAttribute('content') || '' : '';
  const url = new URL(window.location.href);
  const asked = url.searchParams.get('t') || '';
  const old = stored();
  // A filled meta tag means the backend accepted this load's token. With an empty one a ?t= in the address was not
  // accepted, so the stored token is the better guess.
  const t = given || old || asked;
  if (t && t !== old) {
    try { window.localStorage.setItem(TOKEN_KEY, t); } catch (e) { /* storage may be unavailable */ }
  }
  if (url.searchParams.has('t') || url.searchParams.has('c')) {
    // Keep the token and the one-time launch code (already used) out of the address bar. The history of a browser keeps an address as it was opened.
    url.searchParams.delete('t');
    url.searchParams.delete('c');
    window.history.replaceState(null, '', url.pathname + url.search + url.hash);
  }
  return t;
}

let token = readToken();

/** What the last answers said about the session and the connection. main.js shows it. */
export const link = { expired: false, readonly: false, down: null, changed: () => {} };

function note(patch) {
  let differs = false;
  for (const k of Object.keys(patch)) if (link[k] !== patch[k]) { link[k] = patch[k]; differs = true; }
  if (differs) link.changed();
}

function errorText(status, data) {
  const msg = data && typeof data.error === 'string' ? data.error : '';
  if (status === 401 || (status === 403 && /token/i.test(msg))) return '会话已过期';
  if (status >= 500 && !msg) return '后端出错（HTTP ' + status + '）';
  return msg || '请求失败（HTTP ' + status + '）';
}

function refused(status, data) {
  return status === 401 || (status === 403 && !(data && (data.kind === 'host' || data.kind === 'origin')));
}

/** GET (or, with opts.body or opts.method, POST) and the parsed JSON. Rejects with an Error that has status and data. opts.ms: how long to wait
 *  for the whole of an answer that is always quick, so that a backend that hangs does not stop what waits for it. */
export async function api(path, opts = {}) {
  const method = opts.method || (opts.body !== undefined ? 'POST' : 'GET');
  const sent = token;
  const headers = { Accept: 'application/json' };
  if (sent) headers['X-SCPanel-Token'] = sent;
  const limit = opts.ms ? new AbortController() : null, late = limit && setTimeout(() => limit.abort(), opts.ms);
  const init = { method, headers, credentials: 'same-origin', cache: 'no-store', signal: limit ? limit.signal : opts.signal, keepalive: !!opts.keepalive };
  if (opts.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  let r, text;
  try {
    r = await fetch(path, init);
    text = await r.text();
  } catch (e) {
    if (opts.signal && opts.signal.aborted) throw e;
    const err = new Error('连不上本机后端');
    err.network = true;
    throw err;
  } finally { clearTimeout(late); }
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
  if (refused(r.status, data)) {
    // Another tab may have stored the token of a restarted backend: try that one once.
    const fresh = stored();
    if (!opts.retried && fresh && fresh !== sent) {
      token = fresh;
      return api(path, Object.assign({}, opts, { method, retried: true }));
    }
    if (method === 'GET') { if (r.status === 401) note({ expired: true }); }
    else note({ readonly: true });
  }
  if (!r.ok) {
    const err = new Error(errorText(r.status, data));
    err.status = r.status;
    err.data = data;
    throw err;
  }
  note(method === 'GET' ? { expired: false } : { readonly: false });
  return data;
}

export const post = (path, body, opts) => api(path, Object.assign({}, opts, { method: 'POST', body }));

/** "/api/runs", {hours: 24, scope: undefined} → "/api/runs?hours=24" */
export function address(path, params) {
  const q = new URLSearchParams();
  for (const k of Object.keys(params || {})) {
    const v = params[k];
    if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  }
  const s = q.toString();
  return s ? path + '?' + s : path;
}

export const setDown = (err) => note({ down: err });
export const isDemo = () => {
  const m = document.querySelector('meta[name="scpanel-demo"]');
  return !!(m && m.getAttribute('content'));
};
