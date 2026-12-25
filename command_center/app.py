"""Command Center server: REST, MCP, and one WebSocket for live state, cursors, sketches and voice-room signalling."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import jobs, mcp
from .codeindex import CodeIndex
from .sources import ACTIONS, SourceError, load_source
from .store import LeaseConflict, Store

log = logging.getLogger("command_center")
ENV = os.environ.get
MAX_AUDIO = 8 * 1024 * 1024
MAX_PEERS = 60
MAX_BODY = 256 * 1024  # every request except a recording
ROOM_LIMIT = 8  # every participant connects to every other one, so rooms stay small
ID = re.compile(r"^[\w.:-]{1,64}$")
REDACT = re.compile(r"(?i)\b(pass(?:word|phrase)?|secret|token|api[ _-]?key)\b(\s*(?:is|=|:)\s*)\S+|\b(?:ghp|gho|ghs|sk|xox[abprs])[-_][\w-]{16,}|\bAKIA[0-9A-Z]{16}\b")


def redact(text):
    return REDACT.sub(lambda m: f"{m.group(1)}{m.group(2)}[removed]" if m.group(1) else "[removed]", text or "")


class Context:
    def __init__(self):
        self.demo = ENV("CC_SOURCE", "demo") == "demo"
        self.ollama_url = ENV("CC_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        self.voice_url = ENV("CC_VOICE_URL", "").rstrip("/")
        self.bench_model = ENV("CC_BENCH_MODEL", "")
        self.quiet, self.tz = ENV("CC_QUIET_HOURS", ""), ENV("CC_TZ", "UTC")
        self.repo = ENV("CC_REPO", "main")
        self.title = ENV("CC_TITLE", "Command Center")
        self.links = json.loads(ENV("CC_LINKS", "[]"))
        self.store = Store(ENV("CC_STATE_DB", ":memory:"))
        self.index = CodeIndex(ENV("CC_INDEX_DIR", ""), ENV("CC_EMBED_MODEL_DIR") or None)
        self.source = load_source(ENV("CC_SOURCE", "demo"), os.environ)


ctx = Context()


class Hub:
    """Everyone connected right now. Presence is memory-only; board state is in the store."""

    def __init__(self):
        self.peers = {}

    async def send(self, pid, message):
        peer = self.peers.get(pid)
        if peer is None:
            return
        try:
            await asyncio.wait_for(peer["ws"].send_text(json.dumps(message)), 5)
        except (RuntimeError, WebSocketDisconnect, asyncio.TimeoutError, OSError):
            self.peers.pop(pid, None)

    async def broadcast(self, message, skip=None, room=None):
        await asyncio.gather(*(self.send(pid, message) for pid, p in list(self.peers.items())
                               if pid != skip and (room is None or p["room"] == room)))

    def roster(self):
        return [{"id": pid, "name": p["name"], "color": p["color"], "room": p["room"], "muted": p["muted"]} for pid, p in self.peers.items()]


hub = Hub()
_snapshot = {"at": 0.0, "data": None}
_snapshot_lock = asyncio.Lock()
_tasks = set()


async def in_thread(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(None, fn, *args)


def spawn(coro):
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


async def snapshot(max_age=10.0):
    async with _snapshot_lock:
        if _snapshot["data"] is None or time.time() - _snapshot["at"] > max_age:
            _snapshot["data"] = await in_thread(ctx.source.snapshot)
            _snapshot["at"] = time.time()
    own, data = own_state(), dict(_snapshot["data"])
    # an agent holding a lock for a task is working on it, whatever the task row says
    busy = {str(x["task"]).lstrip("#") for x in own["leases"] if x["task"]}
    data["tasks"] = [{**t, "lane": "in_flight"} if t["id"] in busy and t["lane"] in ("backlog", "review") else t for t in data["tasks"]]
    return {**data, "source": ctx.source.name, "fetched_at": _snapshot["at"], **own}


def own_state():
    return {"leases": ctx.store.leases(), "handoffs": ctx.store.handoffs(limit=20), "runs": ctx.store.runs(), "savings": ctx.store.savings()}


async def push_state(fresh=False):
    if hub.peers:
        await hub.broadcast({"type": "state", "state": await snapshot(0 if fresh else 10)})


async def ticker():
    pruned = time.time()  # the store also prunes when it opens
    while True:
        await asyncio.sleep(15)
        try:
            if time.time() - pruned > 6 * 3600:
                pruned = time.time()
                await in_thread(ctx.store.prune)
            await push_state()
        except Exception:  # noqa: BLE001 - the live feed must survive one bad read
            log.exception("state push failed")


@asynccontextmanager
async def lifespan(_app):
    spawn(ticker())
    yield
    for t in list(_tasks):
        t.cancel()


app = FastAPI(title="Command Center", lifespan=lifespan)


def same_origin(headers, host):
    """Browsers name the page a request came from. Another site must not drive this one; tools that send no Origin are fine."""
    if (headers.get("sec-fetch-site") or "").lower() == "cross-site":
        return False
    origin = headers.get("origin")
    return not origin or urllib.parse.urlsplit(origin).netloc.lower() == (host or "").lower()


async def guard(request: Request):
    if not same_origin(request.headers, request.headers.get("host")):
        raise HTTPException(403, "Same-origin request required")


WRITE = [Depends(guard)]


@app.middleware("http")
async def headers(request, call_next):
    size = request.headers.get("content-length", "0")
    if request.url.path.startswith("/api/voice/"):  # a recording: that route counts the bytes as they arrive
        r = await call_next(request)
    elif "transfer-encoding" in request.headers or not size.isdigit():
        r = JSONResponse({"detail": "Send a Content-Length"}, 411)
    elif int(size) > MAX_BODY:
        r = JSONResponse({"detail": "Request too large"}, 413)
    else:
        r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "SAMEORIGIN"
    r.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith(("/api", "/mcp")):
        r.headers["Cache-Control"] = "no-cache"  # assets have no version in their name, so always revalidate
    return r


@app.get("/api/health")
async def health():
    return {"ok": True, "source": ctx.source.name, "peers": len(hub.peers)}


@app.get("/api/config")
async def config():
    return {"title": ctx.title, "source": ctx.source.name, "voice": bool(ctx.voice_url), "assistant": ENV("CC_ASSISTANT", "Assistant"), "repo": ctx.repo, "links": ctx.links,
            "jobs": jobs.catalog(), "quiet_hours": ctx.quiet, "tz": ctx.tz, "room_limit": ROOM_LIMIT}


@app.get("/api/state")
async def state():
    return await snapshot()


class TaskUpdate(BaseModel):
    action: str | None = Field(None, pattern="^(approve|hold|done|cancel)$")
    note: str | None = Field(None, min_length=1, max_length=4000)
    actor: str = Field(min_length=1, max_length=64)


async def update_task(task_id, fields, actor):
    try:
        item = await in_thread(ctx.source.update_task, task_id, fields, actor)
    except SourceError as exc:
        raise HTTPException(502, str(exc)) from exc
    if item is None:
        raise HTTPException(404, "No such task")
    await push_state(fresh=True)
    return {"ok": True}


@app.post("/api/tasks/{task_id}", dependencies=WRITE)
async def task_update(task_id: int, body: TaskUpdate):
    fields = dict(ACTIONS.get(body.action, {}))
    if body.note:
        fields["note"] = body.note
    if not fields:
        raise HTTPException(422, "Nothing to update")
    return await update_task(task_id, fields, body.actor)


class LeaseRequest(BaseModel):
    agent: str = Field(pattern=ID.pattern)
    paths: list[str] = Field(min_length=1, max_length=200)
    repo: str | None = None
    task: str | None = None
    branch: str | None = None
    ttl_seconds: int = 3600


@app.get("/api/leases")
async def leases(repo: str | None = None):
    return ctx.store.leases(repo)


@app.post("/api/leases", status_code=201, dependencies=WRITE)
async def lease_acquire(body: LeaseRequest):
    try:
        lease = ctx.store.acquire(body.agent, body.paths, body.repo or ctx.repo, body.task, body.branch, ttl=body.ttl_seconds)
    except LeaseConflict as exc:
        return JSONResponse({"error": "conflict", "conflicts": exc.conflicts}, 409)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await push_state()
    return lease


@app.post("/api/leases/check", dependencies=WRITE)
async def lease_check(body: LeaseRequest):
    try:
        return {"conflicts": ctx.store.conflicts(body.paths, body.agent, body.repo or ctx.repo)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.delete("/api/leases/{lease_id}", dependencies=WRITE)
async def lease_release(lease_id: int, agent: str):
    if not ctx.store.release(lease_id, agent):
        raise HTTPException(404, "No active lease with that id for that agent")
    await push_state()
    return {"ok": True}


@app.get("/api/search")
async def search(q: str, limit: int = 8):
    result = await in_thread(ctx.index.search, q[:400], max(1, min(limit, 20)))
    if result["results"]:
        ctx.store.record_search(result["returned_tokens"], result["whole_file_tokens"])
    return result


@app.get("/api/graph")
async def graph():
    path = ctx.index.graph_path()
    if path is None:
        raise HTTPException(404, "No code index is installed")
    return FileResponse(path, media_type="application/json")


class JobRequest(BaseModel):
    requested_by: str = Field(min_length=1, max_length=64)
    model: str | None = Field(None, max_length=120)
    override_quiet_hours: bool = False


@app.post("/api/jobs/{name}", status_code=202, dependencies=WRITE)
async def job_start(name: str, body: JobRequest):
    job = jobs.JOBS.get(name)
    if job is None:
        raise HTTPException(404, "No such job")
    if job["heavy"] and not body.override_quiet_hours and jobs.in_quiet_hours(ctx.quiet, ctx.tz):
        raise HTTPException(423, f"Quiet hours ({ctx.quiet}, {ctx.tz}): heavy jobs are paused")
    label = body.model if job.get("takes_model") else None
    run_id = ctx.store.start_run(name, label or (ctx.bench_model if job.get("takes_model") else None), body.requested_by)
    if run_id is None:
        raise HTTPException(409, "That job is already running")

    async def work():
        try:
            metrics = await in_thread(job["run"], ctx, label)
            ctx.store.finish_run(run_id, "completed", metrics)
        except Exception as exc:  # noqa: BLE001 - a failed job is a result to show, not a crash
            log.warning("job %s failed: %s", name, exc)
            ctx.store.finish_run(run_id, "failed", error=f"{type(exc).__name__}: {exc}"[:300])
        await push_state(fresh=name == "fleet-refresh")

    spawn(work())
    await push_state()
    return {"run_id": run_id}


# --- voice: speech goes to the lab's own speech service, never to a cloud API ------------------------------------------------------

def _voice_call(path, body=None, content_type=None):
    req = urllib.request.Request(ctx.voice_url + path, data=body, headers={"Content-Type": content_type} if content_type else {})
    with urllib.request.urlopen(req, timeout=90) as r:  # noqa: S310 - operator-configured base URL
        return r.status, json.load(r)


async def _finish_voice(request_id, room, who):
    for _ in range(80):
        await asyncio.sleep(1.5)
        try:
            code, d = await in_thread(_voice_call, f"/voice/result/{request_id}")
        except (OSError, ValueError):
            break
        if code == 200:
            if not isinstance(d, dict) or not isinstance(d.get("reply_text"), str):
                break
            await hub.broadcast({"type": "assistant", "to": who, "text": redact(d["reply_text"]), "audio": d.get("reply_audio_b64")}, room=room)
            return
    await hub.broadcast({"type": "assistant", "to": who, "text": "I could not finish that one. Please ask again."}, room=room)


@app.post("/api/voice/{peer_id}", dependencies=WRITE)
async def voice(peer_id: str, request: Request):
    """One spoken question from someone in a room. Everybody in the room hears the answer."""
    peer = hub.peers.get(peer_id)
    if not ctx.voice_url:
        raise HTTPException(503, "No speech service is configured")
    if peer is None or not peer["room"]:
        raise HTTPException(409, "Join a room first")
    audio = bytearray()
    async for part in request.stream():
        if len(audio) + len(part) > MAX_AUDIO:  # before copying, so the buffer never passes the limit
            raise HTTPException(413, "Recording too long")
        audio += part
    mark = uuid.uuid4().hex
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="speech.webm"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n").encode() + bytes(audio) + f"\r\n--{mark}--\r\n".encode()
    try:
        _, d = await in_thread(_voice_call, "/voice/utterance", body, f"multipart/form-data; boundary={mark}")
    except urllib.error.HTTPError as exc:
        raise HTTPException(422 if exc.code == 422 else 502, "No speech recognised" if exc.code == 422 else "Speech service error") from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(502, "Speech service unreachable") from exc
    if not isinstance(d, dict) or not isinstance(d.get("transcript"), str):
        raise HTTPException(502, "Speech service sent an unusable answer")
    room, who = peer["room"], peer["name"]
    await hub.broadcast({"type": "heard", "who": who, "text": redact(d["transcript"])}, room=room)
    await hub.broadcast({"type": "assistant", "to": who, "text": redact(str(d.get("reply_text") or d.get("ack_text") or "")), "audio": d.get("reply_audio_b64")}, room=room)
    if d.get("request_id"):
        spawn(_finish_voice(d["request_id"], room, who))
    return {"ok": True}


# --- MCP ---------------------------------------------------------------------------------------------------------------------------

def _run_tool(name, a, data):
    s = ctx.store
    if name == "task_list":
        keep = ("id", "title", "lane", "status", "owner", "priority", "next_step", "blocker", "pr_url")
        return [{k: t.get(k) for k in keep} for t in data["tasks"]
                if a.get("lane") in (None, t["lane"]) and a.get("owner") in (None, t["owner"])]
    if name == "task_note":
        try:
            found = ctx.source.update_task(int(a["task_id"]), {"note": a["note"]}, a["agent"])
        except SourceError as exc:
            raise RuntimeError(str(exc)) from exc
        if found is None:
            raise LookupError("no such task")
        return {"ok": True}
    if name == "lease_acquire":
        try:
            return s.acquire(a["agent"], a["paths"], a.get("repo") or ctx.repo, a.get("task"), a.get("branch"), ttl=a.get("ttl_seconds", 3600))
        except LeaseConflict as exc:
            held = "; ".join(f"{c['agent']} holds {', '.join(c['paths'])}" for c in exc.conflicts)
            raise RuntimeError(f"Conflict: {held}. Work on other files or post a handoff.") from exc
    if name == "lease_renew":
        if not s.renew(a["lease_id"], a["agent"], a.get("ttl_seconds", 3600)):
            raise LookupError("no active lease with that id for that agent; acquire it again")
        return {"ok": True}
    if name == "lease_release":
        if not s.release(a["lease_id"], a["agent"]):
            raise LookupError("no active lease with that id for that agent")
        return {"ok": True}
    if name == "lease_list":
        return s.leases(a.get("repo"))
    if name == "handoff_post":
        return {"handoff_id": s.add_handoff(a["from_agent"], a["to_agent"], a["message"][:8000], a.get("task"))}
    if name == "handoff_inbox":
        return s.handoffs(a["agent"], pending_only=True)
    if name == "handoff_ack":
        return {"ok": s.ack_handoff(a["handoff_id"])}
    if name == "code_search":
        r = ctx.index.search(a["query"][:400], a.get("limit", 8))
        if r["results"]:
            s.record_search(r["returned_tokens"], r["whole_file_tokens"])
        return {"commit": r["meta"].get("commit"), "results": r["results"]}
    if name == "fleet_status":
        return data["fleet"]
    raise LookupError(name)


@app.post("/mcp", dependencies=WRITE)
async def mcp_post(request: Request):
    try:
        message = await request.json()
    except ValueError:
        return JSONResponse(mcp._error(None, -32700, "Parse error"), 400)
    params = message.get("params") if isinstance(message, dict) else None
    wants_data = isinstance(params, dict) and params.get("name") in ("task_list", "fleet_status")
    data = await snapshot() if wants_data else {}
    reply = await in_thread(mcp.handle, message, lambda name, args: _run_tool(name, args, data))
    if reply is None:
        return Response(status_code=202)
    if isinstance(message, dict) and message.get("method") == "tools/call":
        await push_state()
    return JSONResponse(reply)


@app.get("/mcp")
async def mcp_get():
    return Response(status_code=405, headers={"Allow": "POST"})  # no server-initiated stream


# --- realtime ----------------------------------------------------------------------------------------------------------------------

def _num(v, limit=1e6):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > limit:
        raise ValueError("bad number")
    return round(v, 1)


def _ident(v):
    if not isinstance(v, str) or not ID.match(v):
        raise ValueError("bad id")
    return v


def _color(v):
    if not isinstance(v, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        raise ValueError("bad color")
    return v


async def on_message(pid, m):
    peer, kind = hub.peers[pid], m.get("type")
    if kind == "cursor":
        await hub.broadcast({"type": "cursor", "id": pid, "x": _num(m["x"]), "y": _num(m["y"])}, skip=pid)
    elif kind == "card":
        msg = {"type": "card", "id": _ident(m["id"]), "x": _num(m["x"]), "y": _num(m["y"])}
        if m.get("done"):
            ctx.store.move_card(msg["id"], msg["x"], msg["y"])
        await hub.broadcast(msg, skip=pid)
    elif kind == "tidy":
        ctx.store.reset_cards()
        await hub.broadcast({"type": "tidy"})
    elif kind == "note":
        msg = {"type": "note", "id": _ident(m["id"]), "x": _num(m["x"]), "y": _num(m["y"]), "text": str(m.get("text", ""))[:2000], "color": _color(m["color"])}
        if not ctx.store.put_note(msg["id"], msg["x"], msg["y"], msg["text"], msg["color"]):
            await hub.send(pid, {"type": "note-delete", "id": msg["id"]})
            await hub.send(pid, {"type": "error", "text": "The board is full of notes. Delete one first."})
            return
        await hub.broadcast(msg, skip=pid)
    elif kind == "note-delete":
        ctx.store.delete_note(_ident(m["id"]))
        await hub.broadcast({"type": "note-delete", "id": m["id"]}, skip=pid)
    elif kind == "stroke":
        points = [[_num(x), _num(y)] for x, y in m["points"][:2000]]
        data = {"points": points, "color": _color(m["color"])}
        ctx.store.add_stroke(_ident(m["id"]), data)
        await hub.broadcast({"type": "stroke", "id": m["id"], **data}, skip=pid)
    elif kind == "strokes-clear":
        ctx.store.clear_strokes()
        await hub.broadcast({"type": "strokes-clear"})
    elif kind == "rename":
        peer["name"] = str(m["name"]).strip()[:32] or "Guest"
        await hub.broadcast({"type": "roster", "peers": hub.roster()})
    elif kind == "room":
        room = _ident(m["room"]) if m.get("room") else None
        if room and sum(p["room"] == room for p in hub.peers.values()) >= ROOM_LIMIT and peer["room"] != room:
            await hub.send(pid, {"type": "room-full", "room": room, "limit": ROOM_LIMIT})
            return
        peer["room"], peer["muted"] = room, bool(m.get("muted"))
        await hub.broadcast({"type": "roster", "peers": hub.roster()})
    elif kind == "signal":  # WebRTC setup, only between two people in the same room
        target = hub.peers.get(m.get("to"))
        if target and peer["room"] and target["room"] == peer["room"]:
            await hub.send(m["to"], {"type": "signal", "from": pid, "data": m["data"]})
    elif kind == "chat" and peer["room"]:
        text = redact(str(m.get("text", "")).strip()[:1000])
        if text:
            await hub.broadcast({"type": "heard", "who": peer["name"], "text": text}, room=peer["room"])


@app.websocket("/ws")
async def ws(socket: WebSocket, name: str = "Guest", color: str = "#00d4ff"):
    if not same_origin(socket.headers, socket.headers.get("host")) or len(hub.peers) >= MAX_PEERS:
        await socket.close(1008)
        return
    await socket.accept()
    pid = uuid.uuid4().hex[:12]
    hub.peers[pid] = {"ws": socket, "name": name.strip()[:32] or "Guest", "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "#00d4ff",
                      "room": None, "muted": False}
    try:
        await hub.send(pid, {"type": "hello", "id": pid, "board": ctx.store.board(), "state": await snapshot()})
        await hub.broadcast({"type": "roster", "peers": hub.roster()})
        while True:
            raw = await socket.receive_text()
            if len(raw) > 200_000 or pid not in hub.peers:
                break
            try:
                await on_message(pid, json.loads(raw))
            except (ValueError, KeyError, TypeError, AttributeError):
                await hub.send(pid, {"type": "error", "text": "That message was not understood."})
    except WebSocketDisconnect:
        pass
    finally:
        hub.peers.pop(pid, None)
        await hub.broadcast({"type": "roster", "peers": hub.roster()})


WEB = Path(ENV("CC_WEB_DIR", str(Path(__file__).resolve().parent.parent / "web")))
if WEB.is_dir():
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
