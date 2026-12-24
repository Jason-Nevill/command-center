import { h, $, ago, colorOf, initials, toast, safeUrl } from './util.js';
import { api, connect, on, send, me } from './net.js';
import * as wm from './windows.js';
import * as board from './board.js';
import { APPS, app, act, refreshPanels } from './panels.js';

let online = true;
function icon(d) { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), p = document.createElementNS('http://www.w3.org/2000/svg', 'path'); s.setAttribute('viewBox', '0 0 24 24'); s.setAttribute('aria-hidden', 'true'); p.setAttribute('d', d); s.append(p); return s; }
function dock() {
  $('dock').replaceChildren(...APPS.map((a) => h('button', { title: a.title, 'aria-label': a.title, 'aria-pressed': String(wm.isOpen(a.id)), onclick: () => { wm.toggle(a.id); } }, icon(a.icon || 'M4 5h16v14H4zM4 9h16'), h('span', { class: 'l' }, a.title), a.id === 'inbox' && app.state?.inbox.length > 0 && h('span', { class: 'count' }, app.state.inbox.length))));
}
function pulse() {
  const s = app.state, el = $('pulse');
  if (!s) return;
  const problems = [...(online ? [] : ['Connection lost, trying again']), ...s.warnings];
  el.classList.toggle('bad', problems.length > 0);
  const a = s.activity[0];
  el.textContent = problems.length ? problems.join('; ') : a ? `${a.who}: ${a.text}, ${ago(a.at)}` : '';
}
function setState(s) { app.state = s; board.render(s.tasks); refreshPanels(); dock(); pulse(); }

const dlg = $('task');
app.openTask = (id) => {
  const t = app.state.tasks.find((x) => x.id === String(id));
  if (!t) return;
  const note = h('textarea', { rows: '3', 'aria-label': 'Add a note', placeholder: 'Add a note' });
  const go = (action, done) => { dlg.close(); act(t.id, { ...(action && { action }), ...(note.value.trim() && { note: note.value.trim() }) }, done); };
  const line = (k, v) => v && h('div', {}, h('b', {}, k), h('div', { style: { 'white-space': 'pre-wrap', 'overflow-wrap': 'anywhere' } }, v));
  const url = t.pr_url && safeUrl(t.pr_url);
  dlg.replaceChildren(h('div', { class: 'stack' }, h('div', { class: 'row' }, h('h2', { id: 'task-title', class: 'grow' }, t.title), h('button', { class: 'ghost', 'aria-label': 'Close', onclick: () => dlg.close() }, '×')),
    h('div', { class: 'row' }, h('span', { class: 'chip' }, '#' + t.id), h('span', { class: 'chip', style: { color: colorOf(t.owner || '') } }, t.owner || 'unassigned'), h('span', { class: 'chip' }, board.LANES[t.lane][0]), h('span', { class: 'chip' }, t.priority + ' priority'), h('span', { class: 'dim' }, `Updated ${ago(t.updated_at)}`), url && h('a', { href: url, target: '_blank', rel: 'noopener' }, 'Pull request')),
    line('What', t.description), line('Next step', t.next_step), line('Blocked by', t.blocker), line('Notes', t.notes), note,
    h('div', { class: 'row end' }, h('button', { onclick: () => (note.value.trim() ? go(null, 'Note added') : note.focus()) }, 'Add note'),
      t.lane !== 'shipped' && [h('button', { class: 'danger', onclick: () => confirm(`Cancel "${t.title}"?`) && go('cancel', 'Task cancelled') }, 'Cancel task'), t.lane !== 'needs_you' && h('button', { onclick: () => go('hold', 'Task on hold') }, 'Hold'), h('button', { onclick: () => go('done', 'Marked as done') }, 'Mark done'), t.lane === 'needs_you' && h('button', { class: 'primary', onclick: () => go('approve', 'Approved. The task is back in the queue.') }, 'Approve')])));
  dlg.showModal();
};
app.searchCode = (t) => { app.searchFor = t; const had = wm.isOpen('code'), pane = wm.open('code'); if (had) pane.searchFor(t); app.searchFor = ''; };

const pal = $('palette'), q = $('palette-q'), res = $('palette-r');
let picks = [], sel = 0;
function drawPalette() {
  const t = q.value.trim().toLowerCase(), hit = (s) => t.split(/\s+/).every((w) => s.toLowerCase().includes(w));
  picks = [...APPS.filter((a) => hit(a.title)).map((a) => [a.title, 'Open', () => wm.open(a.id)]),
    ...(t ? app.state.tasks.filter((x) => hit(`#${x.id} ${x.title} ${x.owner}`)).slice(0, 7).map((x) => [x.title, '#' + x.id, () => { board.focusTask(x.id); app.openTask(x.id); }]) : []),
    ...(t ? [[`Search the code for "${q.value.trim()}"`, 'Code', () => app.searchCode(q.value.trim())]] : [])].slice(0, 14);
  sel = Math.min(sel, picks.length - 1);
  res.replaceChildren(...picks.map(([a, b, f], i) => h('button', { role: 'option', 'aria-selected': String(i === sel), tabindex: '-1', onclick: () => { pal.close(); f(); } }, h('span', {}, a), h('span', { class: 'dim' }, b))));
}
const openPalette = () => { if (!app.state || pal.open) return; q.value = ''; sel = 0; drawPalette(); pal.showModal(); };
q.addEventListener('input', () => { sel = 0; drawPalette(); });
q.addEventListener('keydown', (e) => { const d = { ArrowDown: 1, ArrowUp: -1 }[e.key]; if (d) { e.preventDefault(); sel = (sel + d + picks.length) % picks.length; drawPalette(); } else if (e.key === 'Enter') { e.preventDefault(); res.children[sel]?.click(); } });
$('palette-open').onclick = openPalette;
document.addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); openPalette(); } });
for (const d of [pal, dlg]) d.addEventListener('click', (e) => { if (e.target === d) d.close(); });

app.peers = [];
on('roster', (m) => {
  app.peers = m.peers;
  $('roster').replaceChildren(...m.peers.slice(0, 7).map((p) => h('button', { class: p.id === me.id ? 'me' : null, style: { background: p.color }, title: p.id === me.id ? `${p.name} (you). Click to change your name.` : p.name + (p.room ? ', in a voice room' : ''), 'aria-label': p.name, onclick: () => (p.id === me.id ? askName() : toast(`${p.name} is here`)) }, initials(p.name))), ...(m.peers.length > 7 ? [h('span', { class: 'dim' }, `+${m.peers.length - 7}`)] : []));
});
on('hello', (m) => setState(m.state));
on('state', (m) => setState(m.state));
on('online', (ok) => { online = ok; pulse(); });
on('error', (m) => toast(m.text, true));
setInterval(() => { pulse(); refreshPanels(); }, 30000);

function askName() {
  const d = $('hello');
  $('hello-name').value = me.name;
  d.showModal();
  return new Promise((r) => { d.addEventListener('close', () => {
    const n = $('hello-name').value.trim() || me.name || 'Guest', first = !me.name;
    me.name = n; me.color = colorOf(n); localStorage.setItem('cc-name', n);
    if (!first) send({ type: 'rename', name: n });
    r();
  }, { once: true }); });
}
(async () => {
  try { app.config = null; if (document.documentElement.hasAttribute('data-static')) { me.name ||= 'You'; await connect(); } app.config = await api('/api/config'); } catch (e) { $('pulse').textContent = `The server did not answer: ${e.message}`; return; }
  document.title = $('title').textContent = app.config.title;
  $('source').textContent = app.config.source === 'live' ? 'Live' : 'Sample data'; $('source').classList.add(app.config.source === 'live' ? 'ok' : 'warn');
  for (const l of app.config.links) if (safeUrl(l.url)) APPS.push({ id: 'link-' + l.id, title: l.title, flush: true, size: [900, 620], mount: (p) => { p.append(h('iframe', { src: safeUrl(l.url), title: l.title, sandbox: 'allow-scripts allow-same-origin allow-popups' })); } });
  for (const a of APPS) wm.register(a.id, a);
  wm.onChange(dock);
  if (!document.documentElement.hasAttribute('data-static')) { if (!me.name) await askName(); me.color = colorOf(me.name); await connect(); }
  const ready = () => { if (!app.state) return setTimeout(ready, 60); wm.restore(innerWidth < 760 ? [] : [{ ids: ['map', 'code'], on: 'map', rect: { x: innerWidth * 0.42, y: innerHeight * 0.36, w: innerWidth * 0.57, h: innerHeight * 0.64 - 78 } }]); dock(); };
  ready();
})();
