// The infinite board: cards in lanes, sticky notes, ink, and everybody's cursor, all in shared world coordinates.
import { h, $, clamp, uid, colorOf } from './util.js';
import { on, send, me } from './net.js';
export const LANES = { needs_you: ['Needs you', '#f5b83f'], in_flight: ['In progress', '#3fd0f5'], review: ['In review', '#a99bff'], backlog: ['Backlog', '#7d93b2'], shipped: ['Shipped', '#58d68d'] };
const LANE_W = 330, CARD_H = 98, ROWS = 10;
const board = $('board'), world = $('world'), layer = $('cards'), ink = $('ink'), cursors = $('cursors');
const view = { x: 40, y: 40, k: 1 };
const cards = new Map(), notes = new Map(), moved = {}, remote = new Map();
let tool = 'move', openTask = () => {}, tasks = [], fitted = false, ends = { w: LANE_W * 5, h: 700 };

export const setOpener = (fn) => { openTask = fn; };
const toWorld = (cx, cy) => { const r = board.getBoundingClientRect(); return [(cx - r.left - view.x) / view.k, (cy - r.top - view.y) / view.k]; };
function apply() {
  world.style.transform = `translate(${view.x}px,${view.y}px) scale(${view.k})`;
  board.style.backgroundPosition = `${view.x}px ${view.y}px`;
  board.style.backgroundSize = `${28 * view.k}px ${28 * view.k}px`;
  $('zoom').textContent = Math.round(view.k * 100) + '%';
  for (const c of remote.values()) drawCursor(c);
}
function zoomAt(cx, cy, factor) {
  const r = board.getBoundingClientRect(), px = cx - r.left, py = cy - r.top, k = clamp(view.k * factor, 0.2, 2.5);
  view.x = px - (px - view.x) * (k / view.k); view.y = py - (py - view.y) * (k / view.k); view.k = k;
  apply();
}
export function fit() {
  const r = board.getBoundingClientRect(), phone = r.width < 760;
  view.k = phone ? 0.85 : clamp(Math.min((r.width - 60) / ends.w, (r.height - 110) / ends.h), 0.35, 1);
  view.x = phone ? 16 : Math.max(24, (r.width - ends.w * view.k) / 2); view.y = 22;
  apply();
}
export function focusTask(id) {
  const c = cards.get(id);
  if (!c) return;
  const r = board.getBoundingClientRect();
  view.k = Math.max(view.k, 0.9);
  view.x = r.width / 2 - (c.x + 144) * view.k; view.y = r.height / 2 - (c.y + 45) * view.k;
  apply(); c.el.focus({ preventScroll: true });
}
const put = (c, x, y) => { c.x = x; c.y = y; c.el.style.left = x + 'px'; c.el.style.top = y + 'px'; };

export function render(list) {
  tasks = list;
  layer.querySelectorAll('.lane').forEach((e) => e.remove());
  const seen = new Set();
  let col = 0, tall = 0;
  for (const [lane, [name, color]] of Object.entries(LANES)) {
    const inLane = tasks.filter((t) => t.lane === lane), cols = Math.max(1, Math.ceil(inLane.length / ROWS));
    layer.prepend(h('div', { class: 'lane', style: { '--c': color, left: col * LANE_W + 'px', top: '0px', width: cols * LANE_W - 30 + 'px' } }, h('b', {}, name), h('span', {}, inLane.length)));
    inLane.forEach((t, i) => {
      seen.add(t.id);
      const home = [(col + Math.floor(i / ROWS)) * LANE_W, 56 + (i % ROWS) * CARD_H];
      let c = cards.get(t.id);
      if (!c) { c = { el: h('button', { class: 'card' }) }; cards.set(t.id, c); c.el.addEventListener('pointerdown', (e) => dragCard(t.id, e)); c.el.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openTask(t.id); } }); layer.append(c.el); }
      c.el.style.setProperty('--c', color);
      c.el.setAttribute('aria-label', `${t.title}. ${name}.`);
      c.el.replaceChildren(h('div', { class: 't' }, t.title), h('div', { class: 'm' }, h('span', { class: 'chip', style: { color: colorOf(t.owner || '') } }, t.owner || 'unassigned'),
        ['urgent', 'high'].includes(t.priority) && h('span', { class: 'chip warn' }, t.priority), t.pr_url && h('span', { class: 'chip info' }, 'PR'), h('span', { class: 'dim' }, '#' + t.id)));
      c.home = home;
      if (!c.held) put(c, ...(moved[t.id] || home));
    });
    tall = Math.max(tall, Math.min(ROWS, inLane.length));
    col += cols;
  }
  for (const [id, c] of cards) if (!seen.has(id)) { c.el.remove(); cards.delete(id); }
  ends = { w: col * LANE_W, h: 60 + tall * CARD_H };
  if (!fitted) { fitted = true; fit(); }
}
function drag(el, e, start, move, done) {
  e.stopPropagation();
  el.setPointerCapture(e.pointerId);
  let far = false;
  const m = (ev) => { const dx = ev.clientX - e.clientX, dy = ev.clientY - e.clientY; if (!far && Math.hypot(dx, dy) < 5) return; far = true; move(start[0] + dx / view.k, start[1] + dy / view.k); };
  const u = () => { el.removeEventListener('pointermove', m); el.removeEventListener('pointerup', u); el.removeEventListener('pointercancel', u); done(far); };
  el.addEventListener('pointermove', m); el.addEventListener('pointerup', u); el.addEventListener('pointercancel', u);
}
const limit = (fn, ms) => { let t = 0; return (...a) => { const n = performance.now(); if (n - t > ms) { t = n; fn(...a); } }; };
const tell = limit(send, 45);
function dragCard(id, e) {
  if (e.button || tool === 'draw') return;
  const c = cards.get(id);
  c.held = true;
  drag(c.el, e, [c.x, c.y], (x, y) => { c.el.classList.add('drag'); put(c, x, y); tell({ type: 'card', id, x, y }); }, (far) => {
    c.held = false; c.el.classList.remove('drag');
    if (far) { moved[id] = [c.x, c.y]; send({ type: 'card', id, x: c.x, y: c.y, done: true }); } else openTask(id);
  });
}
const NOTE_COLORS = ['#ffe08a', '#a5e8ff', '#ffc2b8', '#c9f0a8'];
function showNote(n, focus) {
  let c = notes.get(n.id);
  if (!c) {
    const text = h('div', { contenteditable: 'plaintext-only', role: 'textbox', 'aria-label': 'Note text', 'aria-multiline': 'true' });
    c = { ...n, text, el: h('div', { class: 'note' }, h('button', { 'aria-label': 'Delete note', onclick: () => { c.el.remove(); notes.delete(n.id); send({ type: 'note-delete', id: n.id }); } }, '×'), text) };
    const share = () => send({ type: 'note', id: n.id, x: c.x, y: c.y, text: text.innerText.slice(0, 2000), color: n.color });
    let timer = 0;
    text.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(share, 200); }); text.addEventListener('blur', () => { clearTimeout(timer); if (notes.has(n.id)) share(); }); text.addEventListener('pointerdown', (e) => e.stopPropagation());
    c.el.addEventListener('pointerdown', (e) => { if (!e.target.closest('button')) drag(c.el, e, [c.x, c.y], (x, y) => put(c, x, y), (far) => far && share()); });
    c.el.style.setProperty('--n', n.color);
    notes.set(n.id, c); layer.append(c.el);
  }
  if (document.activeElement !== c.text) c.text.textContent = n.text || '';
  put(c, n.x, n.y);
  if (focus) c.text.focus();
}
function addNote() {
  const r = board.getBoundingClientRect(), [x, y] = toWorld(r.left + r.width / 2 - 90, r.top + r.height / 3);
  const n = { id: uid(), x, y, text: '', color: NOTE_COLORS[notes.size % NOTE_COLORS.length] };
  showNote(n, true); send({ type: 'note', ...n });
}
function stroke(s) {
  if ($('s' + s.id)) return;
  const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  p.id = 's' + s.id; p.setAttribute('stroke', s.color); p.setAttribute('d', line(s.points)); ink.append(p);
  return p;
}
const line = (pts) => 'M' + pts.map((p) => p.map((v) => v.toFixed(1)).join(' ')).join('L') + (pts.length < 2 ? 'l.1 0' : '');
export function setTool(t) {
  tool = t;
  board.classList.toggle('draw', t === 'draw'); world.classList.toggle('board-draw', t === 'draw');
  document.querySelectorAll('[data-tool]').forEach((b) => b.setAttribute('aria-pressed', b.dataset.tool === t));
}
const touches = new Map();
let pinch = 0;
board.addEventListener('pointerdown', (e) => {
  if (e.button === 2) return;
  touches.set(e.pointerId, e);
  board.setPointerCapture(e.pointerId);
  if (touches.size > 1) { pinch = 0; return; }
  if (tool === 'draw') {
    const s = { id: uid(), color: me.color, points: [toWorld(e.clientX, e.clientY)] }, p = stroke(s);
    const m = (ev) => { if (ev.pointerId === e.pointerId && s.points.length < 2000) { s.points.push(toWorld(ev.clientX, ev.clientY)); p.setAttribute('d', line(s.points)); } };
    const u = (ev) => { if (ev.pointerId !== e.pointerId) return; board.removeEventListener('pointermove', m); board.removeEventListener('pointerup', u); board.removeEventListener('pointercancel', u); send({ type: 'stroke', ...s }); };
    board.addEventListener('pointermove', m); board.addEventListener('pointerup', u); board.addEventListener('pointercancel', u);
  } else board.classList.add('panning');
});
board.addEventListener('pointermove', (e) => {
  tellCursor(e);
  const last = touches.get(e.pointerId);
  if (!last) return;
  touches.set(e.pointerId, e);
  if (touches.size === 2) {
    const [a, b] = [...touches.values()], d = Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
    if (pinch) zoomAt((a.clientX + b.clientX) / 2, (a.clientY + b.clientY) / 2, d / pinch);
    pinch = d;
  } else if (tool === 'move') { view.x += e.clientX - last.clientX; view.y += e.clientY - last.clientY; apply(); }
});
for (const t of ['pointerup', 'pointercancel']) board.addEventListener(t, (e) => { touches.delete(e.pointerId); board.classList.remove('panning'); });
board.addEventListener('wheel', (e) => { e.preventDefault(); if (e.ctrlKey || e.metaKey || !e.shiftKey && Math.abs(e.deltaY) >= 100 && !e.deltaX) zoomAt(e.clientX, e.clientY, Math.exp(-e.deltaY * 0.0016)); else { view.x -= e.deltaX; view.y -= e.deltaY; apply(); } }, { passive: false });

// cursors
const tellCursor = limit((e) => { const [x, y] = toWorld(e.clientX, e.clientY); send({ type: 'cursor', x, y }); }, 50);
function drawCursor(c) { c.el.style.transform = `translate(${view.x + c.x * view.k}px,${view.y + c.y * view.k}px)`; }
let people = [];
on('cursor', (m) => {
  let c = remote.get(m.id);
  if (!c) {
    const p = people.find((q) => q.id === m.id);
    if (!p) return;
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    svg.setAttribute('viewBox', '0 0 20 20'); path.setAttribute('d', 'M2 2l15 6.500-6.500 2L8 17z'); svg.append(path);
    c = { el: h('div', { class: 'cur', style: { '--c': p.color } }, svg, h('span', {}, p.name)) };
    remote.set(m.id, c); cursors.append(c.el);
  }
  c.x = m.x; c.y = m.y; c.at = Date.now(); c.el.hidden = false; drawCursor(c);
});
setInterval(() => { for (const c of remote.values()) c.el.hidden = Date.now() - c.at > 20000; }, 4000);
on('roster', (m) => { people = m.peers; for (const [id, c] of remote) { const p = people.find((q) => q.id === id); if (!p) { c.el.remove(); remote.delete(id); } else c.el.lastChild.textContent = p.name; } });
on('hello', (m) => {
  for (const k of Object.keys(moved)) delete moved[k];
  Object.assign(moved, m.board.cards);
  ink.replaceChildren(); m.board.strokes.forEach(stroke);
  for (const c of notes.values()) c.el.remove();
  notes.clear(); m.board.notes.forEach((n) => showNote(n));
});
on('card', (m) => { const c = cards.get(m.id); moved[m.id] = [m.x, m.y]; if (c && !c.held) put(c, m.x, m.y); });
on('tidy', () => { for (const k of Object.keys(moved)) delete moved[k]; for (const c of cards.values()) put(c, ...c.home); });
on('note', (m) => showNote(m));
on('note-delete', (m) => { notes.get(m.id)?.el.remove(); notes.delete(m.id); });
on('stroke', stroke);
on('strokes-clear', () => ink.replaceChildren());

document.querySelectorAll('[data-tool]').forEach((b) => b.addEventListener('click', () => setTool(b.dataset.tool)));
$('add-note').onclick = addNote; $('fit').onclick = fit;
$('tidy').onclick = () => send({ type: 'tidy' });
$('clear-ink').onclick = () => send({ type: 'strokes-clear' });
const mid = (f) => { const r = board.getBoundingClientRect(); zoomAt(r.left + r.width / 2, r.top + r.height / 2, f); };
$('zoom-in').onclick = () => mid(1.2); $('zoom-out').onclick = () => mid(1 / 1.2);
document.addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest('input,textarea,select,[contenteditable],dialog')) return;
  const act = { v: () => setTool('move'), d: () => setTool('draw'), n: addNote, f: fit }[e.key];
  if (act) { e.preventDefault(); act(); }
});
