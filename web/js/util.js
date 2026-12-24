// Text always goes in as text nodes, never as HTML: task notes and chat come from other people and from agents.
export function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'style') for (const [p, x] of Object.entries(v)) el.style.setProperty(p, x);
    else if (k in el && typeof v !== 'string') el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  el.append(...kids.flat(9).filter((x) => x != null && x !== false).map((x) => (x instanceof Node ? x : String(x))));
  return el;
}
export const $ = (id) => document.getElementById(id);
export const uid = () => Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, '0')).join('');
export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
export const initials = (n) => (n.trim().match(/\b\w/g) || ['?']).slice(0, 2).join('').toUpperCase();
export function ago(t) {
  if (!t) return 'never';
  const s = Math.max(0, Date.now() / 1000 - t);
  return s < 60 ? 'just now' : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`;
}
export const until = (t) => { const m = Math.max(0, Math.round((t - Date.now() / 1000) / 60)); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };
export const num = (n) => Number(n).toLocaleString('en-US');
export const safeUrl = (u) => { try { const x = new URL(u, location.href); return ['http:', 'https:'].includes(x.protocol) ? x.href : null; } catch { return null; } };
export function toast(text, bad = false) {
  const el = h('div', { class: bad ? 'toast bad' : 'toast' }, text);
  $('toasts').append(el);
  setTimeout(() => el.remove(), bad ? 8000 : 4500);
}
const AGENT = { claude: '#f0a35e', codex: '#58d68d', gemini: '#8fb4ff', abacus: '#e58bd0', grok: '#d4dbe6', vik: '#3fd0f5' };
const PALETTE = ['#3fd0f5', '#f5b83f', '#58d68d', '#ff9a8b', '#a99bff', '#ef8fd1', '#c7e06a'];
export const colorOf = (name = '') => {
  const key = Object.keys(AGENT).find((a) => name.toLowerCase().startsWith(a));
  return key ? AGENT[key] : PALETTE[[...name].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % PALETTE.length];
};
