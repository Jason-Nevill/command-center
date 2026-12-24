// Serverless demo: fictional data, two scripted teammates, everything kept in this browser tab.
let emit, me, state, graph, chunks, config, seq = 50;
const now = () => Date.now() / 1000, clone = (x) => JSON.parse(JSON.stringify(x));
const mates = [{ id: 'sample-1', name: 'Riley (sample)', color: '#f5b83f', room: 'standup', muted: false }, { id: 'sample-2', name: 'codex (sample)', color: '#58d68d', room: null, muted: false }];
const mine = { room: null, muted: false };
const overlap = (a, b) => a === b || a === '.' || b === '.' || a.startsWith(b + '/') || b.startsWith(a + '/');
const push = () => emit('state', { state: clone(state) });
const roster = () => emit('roster', { peers: [{ id: 'me', name: me.name, color: me.color, ...mine }, ...mates].map((p) => ({ ...p })) });
const fail = (status, detail, data) => { throw Object.assign(new Error(detail), { status, data }); };
export async function start(e, m) {
  emit = e; me = m; me.id = 'me';
  const d = await (await fetch(new URL('../demo.json', import.meta.url))).json();
  ({ state, graph, chunks, config } = d);
  const shift = now() - d.built_at; // keep "5 min ago" true whenever the page is opened
  const walk = (o) => { for (const k in o) { if (o[k] && typeof o[k] === 'object') walk(o[k]); else if (typeof o[k] === 'number' && /(^at|_at)$/.test(k)) o[k] += shift; } };
  walk(state);
  emit('hello', { id: 'me', board: d.board, state: clone(state) }); emit('online', true); roster();
  if (!matchMedia('(prefers-reduced-motion:reduce)').matches) {
    let t = 0;
    setInterval(() => { if (document.hidden) return; t += 0.05; emit('cursor', { id: 'sample-1', x: 560 + 330 * Math.sin(t * 0.61), y: 300 + 190 * Math.sin(t * 0.97) }); emit('cursor', { id: 'sample-2', x: 930 + 260 * Math.cos(t * 0.43), y: 330 + 210 * Math.sin(t * 0.71) }); }, 60);
  }
}
export function send(m) {
  if (m.type === 'room') { Object.assign(mine, { room: m.room || null, muted: !!m.muted }); roster(); } else if (m.type === 'rename') roster();
  else if (m.type === 'chat') emit('heard', { who: me.name, text: m.text }); else if (['tidy', 'strokes-clear'].includes(m.type)) emit(m.type, m);
}
export async function api(path, { method = 'GET', body } = {}) {
  const u = new URL(path, 'http://x'), p = u.pathname.split('/').slice(2);
  if (p[0] === 'config') return config;
  if (p[0] === 'graph') return graph;
  if (p[0] === 'search') {
    const words = (u.searchParams.get('q').toLowerCase().match(/\w+/g) || []);
    const results = chunks.map((c) => ({ ...c, match: 'exact', score: words.reduce((s, w) => s + (c.path.includes(w) ? 3 : 0) + (c.symbols.toLowerCase().includes(w) ? 3 : 0) + (c.body.toLowerCase().includes(w) ? 1 : 0), 0) })).filter((c) => c.score).sort((a, b) => b.score - a.score).slice(0, 8);
    const got = results.reduce((s, r) => s + Math.ceil(r.body.length / 4), 0), whole = results.reduce((s, r) => s + r.file_tokens, 0);
    Object.assign(state.savings, { searches: state.savings.searches + 1, returned_tokens: state.savings.returned_tokens + got, whole_file_tokens: state.savings.whole_file_tokens + whole }); state.savings.net_tokens = state.savings.whole_file_tokens - state.savings.returned_tokens;
    push(); return { results, semantic: false, meta: { commit: graph.commit } };
  }
  if (p[0] === 'tasks') {
    const t = state.tasks.find((x) => x.id === p[1]) || fail(404, 'No such task');
    if (body.action) { t.lane = { approve: 'backlog', hold: 'needs_you', done: 'shipped' }[body.action]; t.updated_at = now(); if (body.action === 'cancel') state.tasks = state.tasks.filter((x) => x !== t); }
    if (body.note) t.notes = (t.notes ? t.notes + '\n' : '') + `[${body.actor}] ${body.note}`;
    state.inbox = state.inbox.filter((i) => i.task_id !== t.id); if (body.action === 'hold') state.inbox.push({ kind: 'task', task_id: t.id, title: t.title, detail: t.description, priority: t.priority, at: now() });
    push(); return { ok: true };
  }
  if (p[0] === 'leases' && method === 'POST') {
    const paths = body.paths.map((x) => x.replace(/^\.\/|\/$/g, '')), conflicts = state.leases.filter((l) => l.agent !== body.agent && l.paths.some((a) => paths.some((b) => overlap(a, b))));
    if (conflicts.length) fail(409, 'Someone else has those files', { conflicts });
    const l = { id: ++seq, agent: body.agent, paths, repo: 'sample', task: null, created_at: now(), expires_at: now() + 3600 }; state.leases.push(l); push(); return l;
  }
  if (p[0] === 'leases' && method === 'DELETE') { const n = state.leases.length; state.leases = state.leases.filter((l) => !(l.id === Number(p[1]) && l.agent === u.searchParams.get('agent'))); if (n === state.leases.length) fail(404, 'No active lease with that id for that agent'); push(); return { ok: true }; }
  if (p[0] === 'jobs') {
    const j = config.jobs.find((x) => x.name === p[1]) || fail(404, 'No such job');
    const r = { id: ++seq, job: j.name, label: j.takes_model ? body.model : null, requested_by: body.requested_by, status: 'running', metrics: {}, started_at: now(), finished_at: null };
    state.runs.unshift(r); push();
    const rnd = (a, b) => Math.round((a + Math.random() * (b - a)) * 10) / 10;
    setTimeout(() => { r.status = 'completed'; r.finished_at = now(); r.metrics = { 'fleet-refresh': { seconds: rnd(1, 3) }, 'search-speed': { p50_ms: rnd(3, 6), p95_ms: rnd(8, 14), avg_tokens_saved: Math.round(rnd(3000, 6000)) }, 'model-speed': { tokens_per_s: rnd(55, 90), load_s: rnd(1, 3), first_token_s: rnd(0.1, 0.4) } }[j.name]; if (j.name === 'fleet-refresh') state.fleet.forEach((f) => { f.checked_at = now(); }); push(); }, 1600);
    return { run_id: r.id };
  }
  return fail(404, 'Not part of the demo');
}
