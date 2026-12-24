// The repository as a 3D map: every point is a file, every line a real reference, every cluster a directory.
import * as THREE from '../vendor/three.module.min.js';
import { OrbitControls } from '../vendor/OrbitControls.js';
import { h, colorOf } from './util.js';
import { api } from './net.js';

export function mountMap(pane, { leases, openSearch }) {
  const box = h('div', { class: 'map' }), info = h('div', { class: 'map-info' }, 'Loading the map');
  const find = h('input', { type: 'search', placeholder: 'Find a file', 'aria-label': 'Find a file on the map', autocomplete: 'off' });
  pane.append(box, h('div', { class: 'map-ui' }, find), info);
  let dead = false, raf = 0, cleanup = () => {};
  (async () => {
    let g;
    try { g = await api('/api/graph'); } catch (e) { info.textContent = e.message; return; }
    if (dead) return;
    let renderer;
    try { renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true }); } catch { info.textContent = 'This browser cannot show 3D. Use code search instead.'; return; }
    const still = matchMedia('(prefers-reduced-motion:reduce)').matches;
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    box.append(renderer.domElement);
    renderer.domElement.setAttribute('role', 'img');
    renderer.domElement.setAttribute('aria-label', `3D map of ${g.nodes.length} files and ${g.edges.length} references`);
    const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(50, 1, 1, 4000);
    const groups = [...new Set(g.nodes.map((n) => n.group))], n = g.nodes.length;
    const hue = new Map(groups.map((x, i) => [x, new THREE.Color().setHSL((i * 0.618034) % 1, 0.72, 0.64)]));
    const pos = new Float32Array(n * 3), col = new Float32Array(n * 3), size = new Float32Array(n), links = g.nodes.map(() => []);
    g.edges.forEach(([a, b], i) => { links[a].push([b, i]); links[b].push([a, i]); });
    g.nodes.forEach((f, i) => { pos.set(f.pos, i * 3); size[i] = 2.2 + Math.min(9, Math.sqrt(f.lines) / 5) + Math.min(5, links[i].length / 4); });
    const radius = g.nodes.reduce((m, f) => Math.max(m, Math.hypot(...f.pos)), 1);
    camera.position.set(0, radius * 0.5, radius * 2.35);
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(pos, 3)); geo.setAttribute('color', new THREE.BufferAttribute(col, 3)); geo.setAttribute('size', new THREE.BufferAttribute(size, 1));
    const mat = new THREE.ShaderMaterial({ transparent: true, depthWrite: false, uniforms: { scale: { value: 1 } },
      vertexShader: 'attribute float size;attribute vec3 color;varying vec3 c;uniform float scale;void main(){c=color;vec4 p=modelViewMatrix*vec4(position,1.);gl_PointSize=max(2.,size*scale/-p.z);gl_Position=projectionMatrix*p;}',
      fragmentShader: 'varying vec3 c;void main(){float d=length(gl_PointCoord-.5);if(d>.5)discard;float core=smoothstep(.5,.12,d);gl_FragColor=vec4(c*(.55+.6*core),.25+.75*core);}' });
    const points = new THREE.Points(geo, mat);
    const lp = new Float32Array(g.edges.length * 6), lc = new Float32Array(g.edges.length * 8);
    g.edges.forEach(([a, b], i) => { lp.set(g.nodes[a].pos, i * 6); lp.set(g.nodes[b].pos, i * 6 + 3); });
    const lgeo = new THREE.BufferGeometry();
    lgeo.setAttribute('position', new THREE.BufferAttribute(lp, 3)); lgeo.setAttribute('color', new THREE.BufferAttribute(lc, 4));
    const lines = new THREE.LineSegments(lgeo, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false }));
    scene.add(lines, points);
    const faint = Math.max(0.1, Math.min(0.5, 400 / Math.max(1, g.edges.length)));
    let picked = -1, query = '', locks = new Map();
    const c = new THREE.Color(), dim = new THREE.Color('#16243a');
    function paint() {
      const near = picked >= 0 ? new Set([picked, ...links[picked].map((x) => x[0])]) : null, q = query.toLowerCase();
      const lit = (i) => (near ? near.has(i) : !q || g.nodes[i].path.toLowerCase().includes(q));
      g.nodes.forEach((f, i) => { const lock = locks.get(i); c.copy(lit(i) ? hue.get(f.group) : dim); if (lock) c.set(lock.color); if (i === picked) c.set('#ffffff'); c.toArray(col, i * 3); });
      g.edges.forEach(([a, b], i) => { const on = near ? a === picked || b === picked : !q || (lit(a) && lit(b)); c.copy(hue.get(g.nodes[a].group)).toArray(lc, i * 8); c.copy(hue.get(g.nodes[b].group)).toArray(lc, i * 8 + 4); lc[i * 8 + 3] = lc[i * 8 + 7] = on ? (near ? 0.9 : q ? 0.5 : faint) : 0.015; });
      geo.attributes.color.needsUpdate = lgeo.attributes.color.needsUpdate = true;
    }
    function relock() {
      locks = new Map();
      for (const l of leases()) g.nodes.forEach((f, i) => { if (l.paths.some((p) => p === '.' || p === f.path || f.path.startsWith(p + '/'))) locks.set(i, { agent: l.agent, color: colorOf(l.agent) }); });
      paint();
    }
    function describe() {
      if (picked < 0) { info.replaceChildren(h('span', { class: 'dim' }, `${g.nodes.length} files, ${g.edges.length} references, commit ${g.commit}. Drag to turn, scroll to zoom, click a point.`)); return; }
      const f = g.nodes[picked], lock = locks.get(picked);
      info.replaceChildren(h('b', {}, f.path), h('div', { class: 'dim' }, `${f.lines} lines, ${links[picked].length} linked files`, lock && ` · locked by ${lock.agent}`),
        h('button', { style: { 'pointer-events': 'auto', 'margin-top': '6px' }, onclick: () => openSearch(f.path) }, 'Show code'));
    }
    const big = groups.map((x) => ({ x, list: g.nodes.filter((f) => f.group === x) })).sort((a, b) => b.list.length - a.list.length).slice(0, 14)
      .map(({ x, list }) => ({ at: new THREE.Vector3(...[0, 1, 2].map((k) => list.reduce((s, f) => s + f.pos[k], 0) / list.length)), el: box.appendChild(h('div', { class: 'map-label' }, x)) }));
    const ctl = new OrbitControls(camera, renderer.domElement);
    Object.assign(ctl, { enableDamping: true, autoRotate: !still, autoRotateSpeed: 0.45, maxDistance: radius * 5, minDistance: 8 });
    ctl.addEventListener('start', () => { ctl.autoRotate = false; });
    let goal = null;
    function pick(i, fly) {
      picked = i; ctl.autoRotate = false; paint(); describe();
      if (i >= 0 && fly) goal = new THREE.Vector3(...g.nodes[i].pos);
    }
    let down = null;
    renderer.domElement.addEventListener('pointerdown', (e) => { down = [e.clientX, e.clientY]; goal = null; });
    renderer.domElement.addEventListener('pointerup', (e) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 5) return;
      const r = renderer.domElement.getBoundingClientRect(), v = new THREE.Vector3();
      let best = -1, dist = 14;
      for (let i = 0; i < n; i++) { v.set(...g.nodes[i].pos).project(camera); if (v.z > 1) continue; const d = Math.hypot((v.x + 1) / 2 * r.width + r.left - e.clientX, (1 - v.y) / 2 * r.height + r.top - e.clientY); if (d < dist) { dist = d; best = i; } }
      pick(best, false);
    });
    find.addEventListener('input', () => { query = find.value.trim(); picked = -1; paint(); const hits = query ? g.nodes.filter((f) => f.path.toLowerCase().includes(query.toLowerCase())).length : 0; if (query) info.textContent = `${hits} matching files. Press Enter to fly to the first.`; else describe(); });
    find.addEventListener('keydown', (e) => { if (e.key === 'Enter') { const q = find.value.trim().toLowerCase(), i = g.nodes.findIndex((f) => q && f.path.toLowerCase().includes(q)); if (i >= 0) pick(i, true); } });
    const fitSize = () => { const w = box.clientWidth, hh = box.clientHeight; if (!w || !hh) return; renderer.setSize(w, hh); camera.aspect = w / hh; camera.updateProjectionMatrix(); mat.uniforms.scale.value = hh * renderer.getPixelRatio() / 1.6; };
    const ro = new ResizeObserver(fitSize); ro.observe(box); fitSize();
    const v = new THREE.Vector3();
    const frame = () => {
      raf = requestAnimationFrame(frame);
      if (!box.clientWidth || document.hidden) return; // hidden tab: draw nothing
      if (goal) { ctl.target.lerp(goal, still ? 1 : 0.09); const d = camera.position.distanceTo(goal); if (d > radius * 0.45) camera.position.lerp(goal, still ? 0.6 : 0.03); else if (ctl.target.distanceTo(goal) < 0.5) goal = null; }
      ctl.update(); renderer.render(scene, camera);
      for (const l of big) { v.copy(l.at).project(camera); l.el.hidden = v.z > 1; l.el.style.transform = `translate(${(v.x + 1) / 2 * box.clientWidth}px,${(1 - v.y) / 2 * box.clientHeight}px) translate(-50%,-50%)`; }
    };
    relock(); describe(); frame();
    pane.relock = relock;
    cleanup = () => { cancelAnimationFrame(raf); ro.disconnect(); ctl.dispose(); geo.dispose(); lgeo.dispose(); mat.dispose(); lines.material.dispose(); renderer.dispose(); };
  })();
  return () => { dead = true; cleanup(); };
}
