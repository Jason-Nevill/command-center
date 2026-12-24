// Voice rooms: audio goes straight between browsers (WebRTC, no relay). Hold to talk to the assistant: that clip goes to the lab's own speech service.
import { h, initials, toast, colorOf } from './util.js';
import { on, send, me, api, isStatic, emit } from './net.js';
export const ROOMS = [['standup', 'Standup'], ['build', 'Build room'], ['quiet', 'Quiet room']];
const state = { room: null, muted: false, stream: null, peers: [], links: new Map(), log: [], full: 6 };
let ctx = null, draw = () => {};
const meters = new Map();

function meter(id, stream) {
  ctx ||= new AudioContext();
  const a = ctx.createAnalyser(); a.fftSize = 256;
  ctx.createMediaStreamSource(stream).connect(a);
  meters.set(id, { a, buf: new Uint8Array(a.fftSize) });
}
setInterval(() => {
  for (const [id, m] of meters) {
    m.a.getByteTimeDomainData(m.buf);
    const v = Math.min(1, Math.max(...m.buf.map((x) => Math.abs(x - 128))) / 50);
    document.querySelectorAll(`[data-peer="${id}"]`).forEach((e) => e.style.setProperty('--v', id === me.id && state.muted ? 0 : v));
  }
}, 90);

function link(id) {
  let l = state.links.get(id);
  if (l) return l;
  const pc = new RTCPeerConnection(); // LAN and VPN only: no public STUN or TURN server is contacted
  const audio = new Audio(); audio.autoplay = true;
  l = { pc, audio, polite: me.id < id, making: false, ignore: false };
  state.links.set(id, l);
  state.stream.getTracks().forEach((t) => pc.addTrack(t, state.stream));
  pc.ontrack = (e) => { audio.srcObject = e.streams[0]; audio.play().catch(() => toast('Click anywhere to hear the room')); meter(id, e.streams[0]); };
  pc.onicecandidate = (e) => e.candidate && send({ type: 'signal', to: id, data: { candidate: e.candidate } });
  pc.onnegotiationneeded = async () => {
    try { l.making = true; await pc.setLocalDescription(); send({ type: 'signal', to: id, data: { description: pc.localDescription } }); } finally { l.making = false; }
  };
  pc.onconnectionstatechange = () => { if (pc.connectionState === 'failed') pc.restartIce(); draw(); };
  return l;
}
function unlink(id) { const l = state.links.get(id); if (l) { l.pc.close(); l.audio.srcObject = null; } state.links.delete(id); meters.delete(id); }
on('signal', async ({ from, data }) => {
  if (!state.room || !state.stream) return;
  const l = link(from), pc = l.pc;
  try {
    if (data.description) {
      const clash = data.description.type === 'offer' && (l.making || pc.signalingState !== 'stable');
      l.ignore = !l.polite && clash;
      if (l.ignore) return;
      await pc.setRemoteDescription(data.description);
      if (data.description.type === 'offer') { await pc.setLocalDescription(); send({ type: 'signal', to: from, data: { description: pc.localDescription } }); }
    } else if (data.candidate) await pc.addIceCandidate(data.candidate);
  } catch (e) { if (!l.ignore) console.error('voice link', e); }
});
on('roster', (m) => {
  state.peers = m.peers;
  const mates = new Set(m.peers.filter((p) => state.room && p.room === state.room && p.id !== me.id).map((p) => p.id));
  for (const id of [...state.links.keys()]) if (!mates.has(id)) unlink(id);
  if (state.stream && !isStatic) for (const id of mates) link(id);
  draw();
});
on('online', (ok) => { if (!ok && state.room) { leave(); toast('Connection lost. You left the voice room.', true); } });
on('room-full', (m) => { leave(); toast(`That room is full (${m.limit} people).`, true); });
const say = (who, text) => { state.log.push({ who, text }); state.log = state.log.slice(-60); draw(); };
on('heard', (m) => say(m.who, m.text));
on('assistant', (m) => {
  say(assistant, m.text);
  if (m.audio && state.room) new Audio('data:audio/wav;base64,' + m.audio).play().catch(() => {});
});
export async function join(room) {
  if (state.room) leave();
  if (!isStatic) {
    if (!navigator.mediaDevices?.getUserMedia) { toast('Browsers only allow the microphone on an https:// address.', true); return; }
    try { state.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); } catch (e) { toast(e.name === 'NotAllowedError' ? 'Microphone access was blocked. Allow it in the address bar.' : 'No microphone was found.', true); return; }
    meter(me.id, state.stream);
  }
  state.room = room; state.muted = false;
  send({ type: 'room', room, muted: false });
  draw();
}
export function leave() {
  stopTalk(true);
  for (const id of [...state.links.keys()]) unlink(id);
  state.stream?.getTracks().forEach((t) => t.stop());
  meters.delete(me.id);
  if (state.room) send({ type: 'room', room: null });
  state.stream = state.room = null;
  draw();
}
function mute() { state.muted = !state.muted; state.stream?.getAudioTracks().forEach((t) => { t.enabled = !state.muted; }); send({ type: 'room', room: state.room, muted: state.muted }); draw(); }
let rec = null, asking = false;
function startTalk() {
  if (rec || asking || !state.room) return;
  if (isStatic) { emit('heard', { who: me.name, text: 'What needs my attention today?' }); setTimeout(() => emit('assistant', { text: 'Two decisions are waiting: the backup retention policy and the staging domain. One host, runner-01, has stopped responding. (Sample reply)' }), 900); return; }
  const tracks = state.stream.getAudioTracks().map((t) => { const c = t.clone(); c.enabled = true; return c; }), parts = [];
  rec = new MediaRecorder(new MediaStream(tracks));
  rec.ondataavailable = (e) => parts.push(e.data);
  rec.onstop = async () => {
    const drop = rec.drop, type = rec.mimeType; rec = null; tracks.forEach((t) => t.stop());
    if (drop || !parts.length) return draw();
    asking = true; draw();
    try { await api(`/api/voice/${me.id}`, { method: 'POST', raw: new Blob(parts, { type }) }); } catch (e) { toast(e.message, true); }
    asking = false; draw();
  };
  rec.start(); draw();
}
function stopTalk(drop = false) { if (rec?.state === 'recording') { rec.drop = drop; rec.stop(); } }

let assistant = 'Assistant';
export function mountVoice(pane, { voice, assistant: name }) {
  assistant = name || assistant;
  const chat = h('input', { placeholder: 'Message the room', 'aria-label': 'Message the room', maxlength: '1000' });
  const body = h('div', { class: 'stack' }), log = h('div', { class: 'log', tabindex: '0', role: 'log', 'aria-label': 'Room transcript' });
  const form = h('form', { onsubmit: (e) => { e.preventDefault(); if (chat.value.trim()) send({ type: 'chat', text: chat.value }); chat.value = ''; } }, chat);
  pane.append(h('div', { class: 'stack' }, body, log, form));
  let sig = '';
  draw = () => {
    const now = JSON.stringify([state.room, state.muted, !!rec, asking, state.peers.map((p) => [p.id, p.name, p.room, p.muted]), [...state.links].map(([i, l]) => [i, l.pc.connectionState])]);
    if (now !== sig) {
      sig = now;
      const here = state.peers.filter((p) => state.room && p.room === state.room);
      const held = document.activeElement?.dataset?.k;
      body.replaceChildren(
        ...ROOMS.map(([id, name]) => {
          const n = state.peers.filter((p) => p.room === id);
          return h('div', { class: 'row' }, h('b', { class: 'grow' }, name), h('span', { class: 'dim' }, n.length ? n.map((p) => p.name).join(', ') : 'empty'),
            state.room === id ? h('button', { 'data-k': id, class: 'danger', onclick: leave }, 'Leave') : h('button', { 'data-k': id, onclick: () => join(id) }, 'Join'));
        }),
        ...(state.room ? [h('div', { class: 'people' }, here.map((p) => {
          const st = state.links.get(p.id)?.pc.connectionState;
          return h('div', { class: 'person' }, h('i', { 'data-peer': p.id, style: { '--c': p.color } }, initials(p.name)), h('div', {}, p.name), h('div', { class: 'dim' }, p.muted ? 'muted' : p.id === me.id ? 'you' : isStatic ? 'sample' : st === 'connected' ? 'connected' : 'connecting'));
        })), h('div', { class: 'row' }, h('button', { 'data-k': 'mute', 'aria-pressed': String(state.muted), onclick: mute }, state.muted ? 'Unmute' : 'Mute'), h('span', { class: 'dim grow' }, 'Audio goes directly between the people in the room.')),
        voice && h('button', { 'data-k': 'talk', class: 'talk' + (rec ? ' on' : ''), disabled: asking, onpointerdown: startTalk, onpointerup: () => stopTalk(), onpointercancel: () => stopTalk(true), onpointerleave: () => stopTalk(),
          onkeydown: (e) => { if (e.key === ' ' && !e.repeat) { e.preventDefault(); startTalk(); } }, onkeyup: (e) => { if (e.key === ' ') { e.preventDefault(); stopTalk(); } } }, asking ? assistant + ' is thinking' : rec ? 'Listening. Let go to send.' : 'Hold to ask ' + assistant)] : []).filter(Boolean));
      if (held) body.querySelector(`[data-k="${held}"]`)?.focus();
      form.hidden = !state.room;
    }
    log.replaceChildren(...state.log.map((l) => h('div', { class: 'say' }, h('b', { style: { '--c': colorOf(l.who) } }, l.who), ' ', l.text)));
    log.scrollTop = log.scrollHeight;
  };
  draw();
  return () => { draw = () => {}; };
}
