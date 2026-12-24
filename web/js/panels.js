import { h, ago, until, num, toast, colorOf, safeUrl } from './util.js';
import { api, me } from './net.js';
import { mountMap } from './map3d.js';
import { mountVoice } from './voice.js';
import { LANES } from './board.js';

export const app = { state: null, config: null, openTask: () => {}, openApp: () => {}, searchFor: '' };
const live = new Set();
export const refreshPanels = () => live.forEach((f) => f());
// Re-render on new state, but never under somebody who is typing or choosing in that panel.
const panel = (render) => (pane) => {
  let last = '';
  const run = (force) => {
    if (!app.state || (!force && pane.contains(document.activeElement) && document.activeElement.matches('input,select,textarea'))) return;
    const next = render(run), html = next.map((n) => (n && n.outerHTML) || '').join('');
    if (html !== last) { const top = pane.scrollTop, k = pane.contains(document.activeElement) && document.activeElement.dataset.k; last = html; pane.replaceChildren(...next.filter(Boolean)); pane.scrollTop = top; if (k) pane.querySelector(`[data-k="${CSS.escape(k)}"]`)?.focus(); }
  };
  const tick = () => run(false);
  run(true); live.add(tick);
  return () => live.delete(tick);
};
const empty = (t) => h('div', { class: 'empty' }, t);
export async function act(id, body, done) {
  try { await api(`/api/tasks/${id}`, { method: 'POST', body: { ...body, actor: me.name } }); toast(done); } catch (e) { toast(e.message, true); }
}
const inbox = panel(() => {
  const list = [...app.state.inbox].sort((a, b) => (b.priority === 'high' || b.priority === 'urgent') - (a.priority === 'high' || a.priority === 'urgent') || b.at - a.at);
  if (!list.length) return [empty('Nothing is waiting for you.')];
  return list.map((i) => h('div', { class: 'item' }, h('div', { class: 'row' }, h('b', { class: 'grow' }, i.title), ['high', 'urgent'].includes(i.priority) && h('span', { class: 'chip warn' }, i.priority), h('span', { class: 'dim' }, ago(i.at))),
    i.detail && h('p', {}, i.detail),
    h('div', { class: 'row', style: { 'margin-top': '8px' } }, i.kind === 'task' ? [h('button', { 'data-k': 'a' + i.task_id, onclick: () => act(i.task_id, { action: 'approve' }, 'Approved. The task is back in the queue.') }, 'Approve'), h('button', { 'data-k': 'o' + i.task_id, class: 'ghost', onclick: () => app.openTask(i.task_id) }, 'Read more')]
      : i.url && safeUrl(i.url) ? h('a', { href: safeUrl(i.url), target: '_blank', rel: 'noopener' }, 'Open the review page') : h('span', { class: 'dim' }, 'Approve this one in chat; it runs commands on a host.'))));
});
const agents = panel(() => {
  const s = app.state;
  return [h('div', { class: 'stack' },
    h('h3', {}, 'File locks'), s.leases.length ? h('div', {}, s.leases.map((l) => h('div', { class: 'item' }, h('div', { class: 'row' }, h('span', { class: 'dot', style: { '--c': colorOf(l.agent) } }), h('b', { class: 'grow' }, l.agent), h('span', { class: 'dim' }, `${until(l.expires_at)} left`)), h('p', { class: 'mono' }, l.paths.join('\n'))))) : h('p', { class: 'dim' }, 'Nobody holds a lock right now.'),
    h('h3', {}, 'Track record'), h('table', {}, h('thead', {}, h('tr', {}, ['Agent', 'Merged', 'Approved', 'Sent back', 'Last review'].map((t, i) => h('th', { class: i && i < 4 ? 'n' : null }, t)))),
      h('tbody', {}, s.agents.map((a) => h('tr', {}, h('td', {}, h('span', { class: 'dot', style: { '--c': colorOf(a.name) } }), a.name), ['merged', 'approved', 'changes_requested'].map((k) => h('td', { class: 'n' }, num(a.score[k] || 0))), h('td', { class: 'dim' }, a.last ? `#${a.last.pr}, ${ago(a.last.at)}` : 'none'))))),
    s.handoffs.length > 0 && h('h3', {}, 'Handoffs'), s.handoffs.length > 0 && h('div', {}, s.handoffs.slice(0, 8).map((x) => h('div', { class: 'item' }, h('b', {}, `${x.from_agent} to ${x.to_agent}`), h('span', { class: 'dim' }, ` ${ago(x.created_at)}${x.acked_at ? ', received' : ''}`), h('p', {}, x.message)))))];
});
const fleet = panel(() => {
  const f = app.state.fleet, rank = { critical: 0, warn: 1 };
  if (!f.length) return [empty('No host data has been collected yet.')];
  const oldest = Math.min(...f.map((x) => x.checked_at || 0)), stale = Date.now() / 1000 - oldest > 3600, bad = f.filter((x) => x.health !== 'ok').length;
  return [h('div', { class: 'stack' }, h('div', { class: 'row' }, h('b', { class: 'grow' }, `${f.length - bad} of ${f.length} hosts healthy`), h('span', { class: 'chip ' + (stale ? 'warn' : 'ok') }, `Checked ${ago(oldest)}`), h('button', { 'data-k': 'rf', onclick: () => runJob('fleet-refresh') }, 'Check now')),
    stale && h('p', { class: 'chip warn', style: { 'white-space': 'normal' } }, 'This is an old reading. Hosts may have changed since.'),
    h('div', { class: 'hosts' }, [...f].sort((a, b) => (rank[a.health] ?? 2) - (rank[b.health] ?? 2) || a.name.localeCompare(b.name)).map((x) => h('div', { class: 'host ' + x.health, title: x.detail || '' }, h('span', { class: 'dot', style: { '--c': { ok: 'var(--green)', warn: 'var(--amber)', critical: 'var(--red)' }[x.health] } }), h('b', {}, x.name), h('div', { class: 'dim' }, x.health === 'ok' ? x.address : x.detail || x.health), !x.secured && h('div', { class: 'dim' }, 'No security agent')))))];
});
async function runJob(name, extra = {}) {
  try { await api(`/api/jobs/${name}`, { method: 'POST', body: { requested_by: me.name, ...extra } }); toast('Started. The result appears in Compute.'); return true; } catch (e) {
    if (e.status === 423 && confirm(`${e.message}. Run it anyway?`)) return runJob(name, { ...extra, override_quiet_hours: true });
    if (e.status !== 423) toast(e.message, true);
    return false;
  }
}
let model = '';
const compute = panel(() => {
  const s = app.state, models = s.models.models || [];
  const jobs = app.config.jobs.map((j) => {
    const going = s.runs.some((r) => r.job === j.name && r.status === 'running');
    const pick = j.takes_model && h('select', { 'aria-label': 'Model', onchange: (e) => { model = e.target.value; } }, models.filter((m) => !m.name.includes('embed')).sort((a, b) => a.size_gb - b.size_gb).map((m) => h('option', { value: m.name, selected: m.name === model }, `${m.name} (${m.size_gb} GB)`)));
    return h('div', { class: 'item' }, h('div', { class: 'row' }, h('b', { class: 'grow' }, j.title), h('button', { 'data-k': j.name, disabled: going, onclick: () => runJob(j.name, pick ? { model: pick.value } : {}) }, going ? 'Running' : 'Run')), h('p', {}, j.help), pick);
  });
  const boards = app.config.jobs.map((j) => {
    const done = s.runs.filter((r) => r.job === j.name && r.status !== 'running').slice(0, 6);
    if (!done.length) return null;
    const keys = Object.keys(j.better);
    return h('div', {}, h('h3', {}, j.title), h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, 'Run'), keys.map((k) => h('th', { class: 'n' }, k.replaceAll('_', ' '))))), h('tbody', {}, done.map((r) => {
      const before = s.runs.find((x) => x.job === r.job && x.label === r.label && x.id < r.id && x.status === 'completed');
      return h('tr', {}, h('td', {}, r.label || r.requested_by, h('div', { class: 'dim' }, ago(r.finished_at))), r.status === 'failed' ? h('td', { colspan: String(keys.length), class: 'chip bad', style: { 'white-space': 'normal' } }, r.error) : keys.map((k) => {
        const v = r.metrics[k], was = before?.metrics[k], pct = was ? Math.round(((v - was) / was) * 100) : 0, good = (pct > 0) === (j.better[k] === 'higher');
        return h('td', { class: 'n' }, v == null ? '-' : num(v), pct !== 0 && h('div', { style: { color: good ? 'var(--green)' : 'var(--red)' } }, `${pct > 0 ? '+' : ''}${pct}%`));
      }));
    }))));
  });
  return [h('div', { class: 'stack' }, h('div', {}, jobs), app.config.quiet_hours && h('p', { class: 'dim' }, `Heavy jobs pause during quiet hours (${app.config.quiet_hours}, ${app.config.tz}).`), h('h2', {}, 'Scoreboard'), boards.some(Boolean) ? boards : h('p', { class: 'dim' }, 'Run a job twice to compare the results.'))];
});
const usage = panel(() => {
  const s = app.state, v = s.savings;
  const quota = s.agents.filter((a) => Object.keys(a.usage).length);
  return [h('div', { class: 'stack' }, h('h3', {}, 'Subscription left'), quota.length ? quota.map((a) => h('div', { class: 'item' }, h('b', {}, a.name), Object.entries(a.usage).map(([w, u]) => h('div', { style: { 'margin-top': '7px' } }, h('div', { class: 'row' }, h('span', { class: 'grow dim' }, w === 'cycle' ? 'This session window' : 'This week'), `${Math.round(u.remaining)}%`, h('span', { class: 'dim' }, ago(u.at))), h('div', { class: 'meter' }, h('i', { style: { width: u.remaining + '%' } }))))))
    : h('p', { class: 'dim' }, 'No agent has reported usage in the last week.'),
  h('h3', {}, `Code search, last ${v.days} days`), h('table', {}, h('tbody', {}, [['Searches', v.searches], ['Tokens returned', v.returned_tokens], ['Tokens in the whole files', v.whole_file_tokens]].map(([a, b]) => h('tr', {}, h('td', {}, a), h('td', { class: 'n' }, num(b)))), h('tr', {}, h('td', {}, h('b', {}, 'Difference')), h('td', { class: 'n' }, h('b', { style: { color: v.net_tokens < 0 ? 'var(--red)' : 'var(--green)' } }, num(v.net_tokens)))))),
  h('p', { class: 'dim' }, 'An estimate at 4 characters per token. It assumes an agent would otherwise read each matching file once, in full.'))];
});
const activity = panel(() => (app.state.activity.length ? app.state.activity.map((a) => h('div', { class: 'item row' }, h('span', { class: 'dot', style: { '--c': colorOf(a.who) } }), h('div', { class: 'grow' }, h('b', {}, a.who), ' ', a.text), h('span', { class: 'dim' }, ago(a.at)))) : [empty('No activity yet.')]));

function code(pane) {
  const q = h('input', { type: 'search', placeholder: 'What are you looking for?', 'aria-label': 'Search the code', value: app.searchFor }), out = h('div', {});
  let turn = 0;
  const go = async () => {
    const mine = ++turn, text = q.value.trim();
    if (!text) { out.replaceChildren(empty('Describe it in plain words, or type an exact name.')); return; }
    try {
      const r = await api(`/api/search?${new URLSearchParams({ q: text })}`);
      if (mine !== turn) return;
      out.replaceChildren(...(r.results.length ? [h('p', { class: 'dim' }, `${r.results.length} matches at commit ${r.meta.commit}. ${r.semantic ? 'Searching words and meaning.' : 'Searching exact words only.'}`), ...r.results.map((x) => h('div', { class: 'item' }, h('div', { class: 'row' }, h('b', { class: 'grow mono', style: { 'overflow-wrap': 'anywhere' } }, `${x.path}:${x.start}`), h('span', { class: 'chip' }, x.match === 'both' ? 'words and meaning' : x.match === 'exact' ? 'words' : 'meaning')), h('pre', { tabindex: '0' }, x.body)))] : [empty('No matches. Try other words.')]));
    } catch (e) { out.replaceChildren(empty(e.message)); }
  };
  pane.append(h('form', { onsubmit: (e) => { e.preventDefault(); go(); } }, q), out);
  pane.searchFor = (t) => { q.value = t; go(); };
  go(); q.focus();
}
const HELP = `tasks [lane]        list tasks (${Object.keys(LANES).join(', ')})
task <id>           open a task
search <words>      search the code
fleet               hosts that need attention
locks               active file locks
lock <path>         lock a file or directory for one hour
unlock <id>         release a lock you hold
run <job>           start a job (fleet-refresh, search-speed)
who                 people here now
clear               empty this screen`;
const lines = [];
function consolePane(pane) {
  const out = h('div', { class: 'out', role: 'log', tabindex: '0' }, lines.join('\n') || 'Type help to see the commands. This is not a shell: only these commands exist.'), q = h('input', { 'aria-label': 'Command', autocomplete: 'off', spellcheck: 'false', autocapitalize: 'off' });
  const print = (t) => { lines.push(t); lines.splice(0, lines.length - 400); out.textContent = lines.join('\n'); out.scrollTop = 1e9; };
  const past = []; let at = 0;
  const cmds = {
    help: () => HELP,
    tasks: (l) => app.state.tasks.filter((t) => (l ? t.lane === l : t.lane !== 'shipped')).map((t) => `#${t.id.padEnd(6)}${t.lane.padEnd(11)}${(t.owner || '-').padEnd(14)}${t.title}`).join('\n') || 'None.',
    task: (id) => { const t = app.state.tasks.find((x) => x.id === id?.replace('#', '')); if (!t) return 'No such task on the board.'; app.openTask(t.id); return `Opened #${t.id}.`; },
    search: async (...w) => { const r = await api(`/api/search?${new URLSearchParams({ q: w.join(' ') })}`); return r.results.map((x) => `${x.path}:${x.start}-${x.end}  ${x.symbols.slice(0, 70)}`).join('\n') || 'No matches.'; },
    fleet: () => app.state.fleet.filter((x) => x.health !== 'ok').map((x) => `${x.name.padEnd(22)}${(x.health || 'unknown').padEnd(10)}${x.detail || ''}`).join('\n') || 'Every host is healthy.',
    locks: () => app.state.leases.map((l) => `${String(l.id).padEnd(5)}${l.agent.padEnd(14)}${until(l.expires_at).padEnd(12)}${l.paths.join(', ')}`).join('\n') || 'No locks.',
    lock: async (...p) => { if (!p.length) return 'Which path?'; try { const l = await api('/api/leases', { method: 'POST', body: { agent: who(), paths: p } }); return `Locked as ${l.agent} (id ${l.id}).`; } catch (e) { return e.data?.conflicts ? e.data.conflicts.map((c) => `${c.agent} already holds ${c.paths.join(', ')}.`).join('\n') : e.message; } },
    unlock: async (id) => { await api(`/api/leases/${Number(id) || 0}?agent=${encodeURIComponent(who())}`, { method: 'DELETE' }); return 'Released.'; },
    run: async (j) => ((await runJob(j)) ? 'Started. See Compute for the result.' : 'Not started.'),
    who: () => app.peers.map((p) => p.name + (p.room ? ` (in ${p.room})` : '')).join('\n'),
    clear: () => { lines.length = 0; return null; },
  };
  const who = () => me.name.replace(/[^\w.:-]+/g, '-');
  q.addEventListener('keydown', (e) => { const d = { ArrowUp: -1, ArrowDown: 1 }[e.key]; if (d) { e.preventDefault(); at = Math.max(0, Math.min(past.length, at + d)); q.value = past[at] || ''; } });
  pane.append(h('div', { class: 'con' }, out, h('form', { onsubmit: async (e) => {
    e.preventDefault();
    const text = q.value.trim(); q.value = '';
    if (!text) return;
    past.push(text); at = past.length; print('> ' + text);
    const [c, ...a] = text.split(/\s+/);
    try { const r = Object.hasOwn(cmds, c) ? await cmds[c](...a) : `Unknown command: ${c}. Type help.`; if (r === null) out.textContent = ''; else print(r); } catch (x) { print(x.message); }
  } }, '>', q)));
  q.focus();
}
const I = { inbox: 'M3 13l3-8h12l3 8v6H3zM3 13h5l1.500 3h5L16 13h5', agents: 'M12 3v3M6 8h12v10H6zM9.500 12v2M14.500 12v2M3 12v3M21 12v3', fleet: 'M4 4h16v6H4zM4 14h16v6H4zM7.500 7h.1M7.500 17h.1', map: 'M12 3l8 4.500v9L12 21l-8-4.500v-9zM12 12l8-4.500M12 12v9M12 12L4 7.500', code: 'M10.500 4a6.500 6.500 0 100 13 6.500 6.500 0 000-13zM15.500 15.500L21 21', voice: 'M12 3a3 3 0 00-3 3v5a3 3 0 006 0V6a3 3 0 00-3-3zM5.500 11a6.500 6.500 0 0013 0M12 17.500V21', compute: 'M6 6h12v12H6zM10 10h4v4h-4zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4', usage: 'M4 20V10M10 20V4M16 20v-7M21 20H3', activity: 'M3 12h4l3-8 4 16 3-8h4', console: 'M4 6l6 6-6 6M12 19h8' };
export const APPS = [
  ['inbox', 'Needs you', { mount: inbox, size: [430, 470] }], ['agents', 'Agents', { mount: agents, size: [500, 520] }], ['fleet', 'Fleet', { mount: fleet, size: [560, 520] }],
  ['map', 'Code map', { flush: true, size: [760, 580], mount: (p) => { const stop = mountMap(p, { leases: () => app.state?.leases || [], openSearch: (t) => app.searchCode(t) }); let sig = ''; const f = () => { const n = JSON.stringify(app.state.leases.map((l) => [l.agent, l.paths])); if (n !== sig && p.relock) { sig = n; p.relock(); } }; live.add(f); return () => { live.delete(f); stop(); }; } }],
  ['code', 'Code search', { mount: code, size: [620, 520] }], ['voice', 'Voice rooms', { mount: (p) => mountVoice(p, app.config), size: [400, 560] }], ['compute', 'Compute', { mount: compute, size: [500, 560] }],
  ['usage', 'Usage', { mount: usage, size: [420, 520] }], ['activity', 'Activity', { mount: activity, size: [460, 480] }], ['console', 'Console', { mount: consolePane, flush: true, size: [640, 380] }],
].map(([id, title, o]) => ({ id, title, icon: I[id], ...o }));
