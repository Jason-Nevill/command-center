// Floating windows with browser-style tabs: drag a tab out for its own window, or drop it on another window's bar to merge them.
import { h, $, clamp } from './util.js';
const wins = new Set();
const apps = {};
const panes = {}; // app id -> { win, tab, pane, stop }
const listeners = [];
let z = 20;
const TOP = 58, SMALL = matchMedia('(max-width:760px)');
export const register = (id, app) => { apps[id] = app; };
export const isOpen = (id) => !!panes[id];
export const onChange = (fn) => listeners.push(fn);
const changed = () => { listeners.forEach((f) => f()); save(); };

function save() {
  localStorage.setItem('cc-windows', JSON.stringify([...wins].map((w) => ({ rect: w.rect, ids: w.ids, on: w.on }))));
}
function place(w, r) {
  const W = innerWidth, H = innerHeight;
  const width = clamp(r.w, 300, W - 8), height = clamp(r.h, 200, H - TOP - 4);
  w.rect = { w: width, h: height, x: clamp(r.x, 60 - width, W - 60), y: clamp(r.y, TOP, H - 50) };
  Object.assign(w.el.style, { left: w.rect.x + 'px', top: w.rect.y + 'px', width: width + 'px', height: height + 'px' });
}
export function focus(w) {
  for (const o of wins) o.el.classList.toggle('top', o === w);
  w.el.style.zIndex = ++z;
  // windows stay under the header (40): renumber before the counter reaches it
  if (z >= 38) { z = 20; [...wins].sort((a, b) => a.el.style.zIndex - b.el.style.zIndex).forEach((o) => { o.el.style.zIndex = ++z; }); }
}
function makeWindow(rect) {
  const tabs = h('div', { class: 'tabs', role: 'tablist' }), body = h('div', { class: 'cc-window-content' });
  const w = { ids: [], on: null, tabs, body };
  const half = (side) => h('button', { class: 'snapb', title: `Snap ${side}`, 'aria-label': `Snap window ${side}`, onclick: () => place(w, zone(side)) }, side === 'left' ? '◧' : side === 'right' ? '◨' : '▢');
  const bar = h('div', { class: 'bar' }, tabs, h('div', { class: 'ctl' }, half('left'), half('right'), half('full')));
  w.el = h('section', { class: 'win' }, bar, body, h('div', { class: 'grip', onpointerdown: (e) => resize(w, e) }));
  w.bar = bar;
  bar.addEventListener('pointerdown', (e) => { if (!e.target.closest('button')) dragWindow(w, e); });
  bar.addEventListener('dblclick', (e) => { if (!e.target.closest('button')) place(w, zone('full')); });
  w.el.addEventListener('pointerdown', () => focus(w), true);
  $('windows').append(w.el);
  wins.add(w);
  place(w, rect);
  focus(w);
  return w;
}
function zone(side) {
  const H = innerHeight - TOP - 74, W = innerWidth - 16;
  return side === 'full' ? { x: 8, y: TOP, w: W, h: H } : { x: side === 'left' ? 8 : 12 + W / 2, y: TOP, w: W / 2 - 4, h: H };
}
function track(e, move, done) {
  e.preventDefault();
  const t = e.currentTarget;
  t.setPointerCapture(e.pointerId);
  const m = (ev) => move(ev), u = (ev) => { t.removeEventListener('pointermove', m); t.removeEventListener('pointerup', u); t.removeEventListener('pointercancel', u); done?.(ev); };
  t.addEventListener('pointermove', m); t.addEventListener('pointerup', u); t.addEventListener('pointercancel', u);
}
function resize(w, e) {
  const s = { x: e.clientX, y: e.clientY, ...{ w: w.rect.w, h: w.rect.h } };
  track(e, (ev) => place(w, { ...w.rect, w: s.w + ev.clientX - s.x, h: s.h + ev.clientY - s.y }), save);
}
const barUnder = (x, y, not) => [...wins].filter((o) => o !== not).sort((a, b) => b.el.style.zIndex - a.el.style.zIndex).find((o) => { const r = o.bar.getBoundingClientRect(); return x > r.left && x < r.right && y > r.top && y < r.bottom; });
function dragWindow(w, e) {
  if (SMALL.matches) return;
  const s = { x: e.clientX - w.rect.x, y: e.clientY - w.rect.y };
  let target = null, side = null;
  track(e, (ev) => {
    place(w, { ...w.rect, x: ev.clientX - s.x, y: ev.clientY - s.y });
    ({ target, side } = hint(ev, w));
  }, () => {
    clearHint();
    if (target) { for (const id of [...w.ids]) attach(id, target); } else if (side) place(w, zone(side));
    changed();
  });
}
function hint(ev, w) {
  const target = barUnder(ev.clientX, ev.clientY, w);
  for (const o of wins) o.el.classList.toggle('merge', o === target);
  const side = target ? null : ev.clientX < 14 ? 'left' : ev.clientX > innerWidth - 14 ? 'right' : ev.clientY < TOP - 14 ? 'full' : null;
  $('snap').hidden = !side;
  if (side) { const q = zone(side); Object.assign($('snap').style, { left: q.x + 'px', top: q.y + 'px', width: q.w + 'px', height: q.h + 'px' }); }
  return { target, side };
}
function clearHint() { $('snap').hidden = true; for (const o of wins) o.el.classList.remove('merge'); }
function dragTab(id, e) {
  if (SMALL.matches) return;
  const from = { x: e.clientX, y: e.clientY };
  let torn = null, target = null, side = null;
  const move = (ev) => {
    if (!torn) {
      if (Math.hypot(ev.clientX - from.x, ev.clientY - from.y) < 24) return;
      const w = panes[id].win;
      torn = w.ids.length === 1 ? w : makeWindow({ ...w.rect, x: ev.clientX - 80, y: ev.clientY - 18 });
      if (torn !== w) attach(id, torn);
    }
    place(torn, { ...torn.rect, x: ev.clientX - 80, y: ev.clientY - 18 });
    ({ target, side } = hint(ev, torn));
  };
  // listen on the document: the tab element itself moves to another window mid-drag
  const up = () => {
    document.removeEventListener('pointermove', move); document.removeEventListener('pointerup', up); document.removeEventListener('pointercancel', up);
    clearHint();
    if (torn && target) attach(id, target); else if (torn && side) place(torn, zone(side));
    if (torn) changed();
  };
  document.addEventListener('pointermove', move); document.addEventListener('pointerup', up); document.addEventListener('pointercancel', up);
}
function attach(id, w) {
  const p = panes[id], old = p.win;
  if (old === w) return;
  p.win = w;
  w.tabs.append(p.tab); w.body.append(p.pane); w.ids.push(id);
  if (old) detach(id, old);
  select(id);
}
function detach(id, w) {
  w.ids = w.ids.filter((x) => x !== id);
  if (!w.ids.length) { w.el.remove(); wins.delete(w); } else if (w.on === id) select(w.ids.at(-1));
}
function select(id) {
  const w = panes[id].win;
  w.on = id;
  for (const x of w.ids) {
    const on = x === id;
    panes[x].tab.classList.toggle('on', on); panes[x].pane.hidden = !on;
    panes[x].tab.firstChild.setAttribute('aria-selected', on);
  }
  w.el.setAttribute('aria-label', apps[id].title);
  focus(w);
}
function build(id) {
  const app = apps[id];
  const pane = h('div', { class: 'pane' + (app.flush ? ' flush' : ''), role: 'tabpanel', 'aria-label': app.title });
  const button = h('button', { role: 'tab', onclick: () => { select(id); changed(); }, onpointerdown: (e) => dragTab(id, e), onkeydown: (e) => {
    const ids = panes[id].win.ids, step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (step) { const next = ids[(ids.indexOf(id) + step + ids.length) % ids.length]; select(next); panes[next].tab.firstChild.focus(); }
  } }, app.title);
  const tab = h('div', { class: 'tab' }, button, h('button', { class: 'x', 'aria-label': `Close ${app.title}`, onclick: () => close(id) }, '×'));
  panes[id] = { win: null, tab, pane, stop: null };
  return panes[id];
}
export function open(id, rect) {
  if (!apps[id]) return null;
  if (!panes[id]) {
    const p = build(id), size = apps[id].size || [440, 460], n = wins.size;
    // On a phone there is room for one window, so apps become tabs of it.
    const host = SMALL.matches && [...wins][0];
    attach(id, host || makeWindow(rect || { x: innerWidth - size[0] - 30 - n * 34, y: TOP + 14 + n * 30, w: size[0], h: size[1] }));
    p.stop = apps[id].mount(p.pane) || null;
  } else select(id);
  changed();
  return panes[id].pane;
}
export function close(id) {
  const p = panes[id];
  if (!p) return;
  p.stop?.();
  delete panes[id];
  p.tab.remove(); p.pane.remove();
  p.win.ids = p.win.ids.filter((x) => x !== id);
  if (!p.win.ids.length) { p.win.el.remove(); wins.delete(p.win); } else if (p.win.on === id) select(p.win.ids.at(-1));
  changed();
}
export const toggle = (id) => (panes[id] && panes[id].win.on === id && panes[id].win.el.classList.contains('top') ? close(id) : open(id));
export function restore(fallback) {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem('cc-windows')); } catch { /* start fresh */ }
  if (!Array.isArray(saved)) saved = fallback;
  for (const s of saved) {
    const ids = (s.ids || []).filter((i) => apps[i] && !panes[i]);
    if (!ids.length) continue;
    open(ids[0], s.rect);
    const w = panes[ids[0]].win;
    for (const id of ids.slice(1)) { const p = build(id); attach(id, w); p.stop = apps[id].mount(p.pane) || null; }
    if (panes[s.on]) select(s.on);
  }
  changed();
}
addEventListener('resize', () => { for (const w of wins) place(w, w.rect); });
