// One interface, two backends: the real server, or static.js for a hosted demo with no server at all.
const STATIC = document.documentElement.hasAttribute('data-static');
const listeners = {};
export const on = (type, fn) => (listeners[type] ||= []).push(fn);
export const emit = (type, m) => (listeners[type] || []).forEach((fn) => fn(m));
export const me = { id: null, name: localStorage.getItem('cc-name') || '', color: '#3fd0f5' };
export const isStatic = STATIC;
let backend = null, socket = null, retry = 0;

export async function api(path, { method = 'GET', body, raw } = {}) {
  if (backend) return backend.api(path, { method, body, raw });
  const r = await fetch(path.replace(/^\//, ''), { method, headers: raw ? {} : { 'Content-Type': 'application/json' }, body: raw || (body && JSON.stringify(body)) });
  const data = await r.json().catch(() => null);
  if (!r.ok) {
    const e = new Error(data?.conflicts ? 'Someone else has those files' : typeof data?.detail === 'string' ? data.detail : `Request failed (${r.status})`);
    e.status = r.status; e.data = data;
    throw e;
  }
  return data;
}
export function send(m) {
  if (backend) backend.send(m);
  else if (socket?.readyState === 1) socket.send(JSON.stringify(m));
}
export async function connect() {
  if (STATIC) { backend = await import('./static.js'); await backend.start(emit, me); return; }
  const u = new URL('ws', location.href);
  u.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  u.search = new URLSearchParams({ name: me.name, color: me.color });
  socket = new WebSocket(u);
  socket.onopen = () => { retry = 0; emit('online', true); };
  socket.onmessage = (e) => { const m = JSON.parse(e.data); if (m.type === 'hello') me.id = m.id; emit(m.type, m); };
  socket.onclose = () => { emit('online', false); setTimeout(connect, Math.min(15000, 800 * 2 ** retry++)); };
}
