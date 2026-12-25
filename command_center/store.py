"""State owned by the Command Center itself (SQLite): path leases, board layout, sketches, handoffs, job runs.

Lab data (tasks, fleet, agents) is NOT stored here; it is read through sources.py.
"""
from __future__ import annotations

import json
import posixpath
import sqlite3
import threading
import time
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS leases (
    id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, repo TEXT NOT NULL, task TEXT, branch TEXT, note TEXT,
    created_at REAL NOT NULL, expires_at REAL NOT NULL, released_at REAL);
CREATE TABLE IF NOT EXISTS lease_paths (lease_id INTEGER NOT NULL REFERENCES leases(id), path TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS lease_paths_id ON lease_paths(lease_id);
CREATE TABLE IF NOT EXISTS handoffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, from_agent TEXT NOT NULL, to_agent TEXT NOT NULL, task TEXT,
    message TEXT NOT NULL, created_at REAL NOT NULL, acked_at REAL);
CREATE TABLE IF NOT EXISTS cards (id TEXT PRIMARY KEY, x REAL NOT NULL, y REAL NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY, x REAL NOT NULL, y REAL NOT NULL, text TEXT NOT NULL, color TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS strokes (id TEXT PRIMARY KEY, data TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT NOT NULL, label TEXT, requested_by TEXT, status TEXT NOT NULL,
    metrics TEXT, error TEXT, started_at REAL NOT NULL, finished_at REAL);
CREATE TABLE IF NOT EXISTS searches (at REAL NOT NULL, returned_tokens INTEGER NOT NULL, whole_file_tokens INTEGER NOT NULL);
"""

MAX_TTL = 8 * 3600
MAX_STROKES = 400
MAX_CARDS = 2000   # past this the longest-unmoved cards go back to their automatic place
MAX_NOTES = 500
KEEP_DAYS = 90


class LeaseConflict(Exception):
    def __init__(self, conflicts):
        super().__init__("path already leased")
        self.conflicts = conflicts


def normalize_path(raw: str) -> str:
    """Repo-relative, no traversal. '.' means the whole repository."""
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw or "*" in raw or len(raw) > 512:
        raise ValueError(f"invalid path {raw!r} (use a file or directory, not a glob)")
    p = posixpath.normpath(raw.strip().replace("\\", "/"))
    if p.startswith("/") or p == ".." or p.startswith("../"):
        raise ValueError(f"path must be inside the repository: {raw!r}")
    return p


def paths_overlap(a: str, b: str) -> bool:
    return a == b or a == "." or b == "." or a.startswith(b + "/") or b.startswith(a + "/")


class Store:
    def __init__(self, path: str = ":memory:"):
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
        self._db.row_factory = sqlite3.Row
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        # A run left 'running' by a crash or restart is not running any more.
        self._db.execute("UPDATE runs SET status='failed', error='service restarted', finished_at=? WHERE status='running'",
                         (time.time(),))
        self.prune()

    def prune(self, now=None):
        """Finished history is kept for a while, not forever. Active locks and anything on the board are never touched."""
        old = (now or time.time()) - KEEP_DAYS * 86400
        with self._tx() as db:
            db.execute("DELETE FROM leases WHERE coalesce(released_at, expires_at) < ?", (old,))
            db.execute("DELETE FROM lease_paths WHERE lease_id NOT IN (SELECT id FROM leases)")
            db.execute("DELETE FROM handoffs WHERE created_at < ?", (old,))
            db.execute("DELETE FROM runs WHERE finished_at < ?", (old,))
            db.execute("DELETE FROM searches WHERE at < ?", (old,))

    @contextmanager
    def _tx(self):
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _all(self, sql, args=()):
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    # -- leases -----------------------------------------------------------
    def leases(self, repo=None, now=None):
        now = now or time.time()
        rows = self._all("SELECT * FROM leases WHERE released_at IS NULL AND expires_at > ? ORDER BY id", (now,))
        out = []
        for r in rows:
            if repo and r["repo"] != repo:
                continue
            r["paths"] = [p["path"] for p in self._all("SELECT path FROM lease_paths WHERE lease_id=? ORDER BY path", (r["id"],))]
            out.append(r)
        return out

    def conflicts(self, paths, agent, repo, now=None):
        paths = [normalize_path(p) for p in paths]
        found = []
        for lease in self.leases(repo, now):
            if lease["agent"] == agent:
                continue
            hits = sorted({held for held in lease["paths"] for p in paths if paths_overlap(held, p)})
            if hits:
                found.append({"lease_id": lease["id"], "agent": lease["agent"], "paths": hits,
                              "task": lease["task"], "expires_at": lease["expires_at"]})
        return found

    def acquire(self, agent, paths, repo, task=None, branch=None, note=None, ttl=3600, now=None):
        if not paths:
            raise ValueError("at least one path is required")
        paths = sorted({normalize_path(p) for p in paths})
        if not 30 <= ttl <= MAX_TTL:
            raise ValueError(f"ttl must be between 30 and {MAX_TTL} seconds")
        now = now or time.time()
        with self._tx() as db:  # check and insert are one atomic step
            found = self.conflicts(paths, agent, repo, now)
            if found:
                raise LeaseConflict(found)
            cur = db.execute("INSERT INTO leases(agent,repo,task,branch,note,created_at,expires_at) VALUES(?,?,?,?,?,?,?)",
                             (agent, repo, task, branch, note, now, now + ttl))
            db.executemany("INSERT INTO lease_paths VALUES(?,?)", [(cur.lastrowid, p) for p in paths])
            lease_id = cur.lastrowid
        return next(x for x in self.leases(repo, now) if x["id"] == lease_id)

    def renew(self, lease_id, agent, ttl=3600, now=None):
        if not 30 <= ttl <= MAX_TTL:
            raise ValueError(f"ttl must be between 30 and {MAX_TTL} seconds")
        now = now or time.time()
        with self._tx() as db:  # an expired lease cannot come back: somebody else may hold the path by now
            return db.execute("UPDATE leases SET expires_at=? WHERE id=? AND agent=? AND released_at IS NULL AND expires_at>?",
                              (now + ttl, lease_id, agent, now)).rowcount == 1

    def release(self, lease_id, agent):
        with self._tx() as db:
            return db.execute("UPDATE leases SET released_at=? WHERE id=? AND agent=? AND released_at IS NULL",
                              (time.time(), lease_id, agent)).rowcount == 1

    # -- handoffs ---------------------------------------------------------
    def add_handoff(self, from_agent, to_agent, message, task=None):
        with self._tx() as db:
            return db.execute("INSERT INTO handoffs(from_agent,to_agent,task,message,created_at) VALUES(?,?,?,?,?)",
                              (from_agent, to_agent, task, message, time.time())).lastrowid

    def handoffs(self, to_agent=None, pending_only=False, limit=50):
        sql, args = "SELECT * FROM handoffs WHERE 1=1", []
        if to_agent:
            sql += " AND to_agent=?"
            args.append(to_agent)
        if pending_only:
            sql += " AND acked_at IS NULL"
        return self._all(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))

    def ack_handoff(self, handoff_id):
        with self._tx() as db:
            return db.execute("UPDATE handoffs SET acked_at=? WHERE id=? AND acked_at IS NULL",
                              (time.time(), handoff_id)).rowcount == 1

    # -- board ------------------------------------------------------------
    def board(self):
        return {"cards": {r["id"]: [r["x"], r["y"]] for r in self._all("SELECT * FROM cards")},
                "notes": self._all("SELECT id,x,y,text,color FROM notes"),
                "strokes": [{"id": r["id"], **json.loads(r["data"])} for r in self._all("SELECT * FROM strokes ORDER BY created_at")]}

    def move_card(self, card_id, x, y):
        with self._tx() as db:
            db.execute("INSERT INTO cards VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET x=excluded.x,y=excluded.y,updated_at=excluded.updated_at",
                       (card_id, x, y, time.time()))
            db.execute("DELETE FROM cards WHERE id NOT IN (SELECT id FROM cards ORDER BY updated_at DESC, rowid DESC LIMIT ?)", (MAX_CARDS,))

    def reset_cards(self):
        with self._tx() as db:
            db.execute("DELETE FROM cards")

    def put_note(self, note_id, x, y, text, color):
        """False if the board is full. Somebody's words are never dropped to make room for new ones."""
        with self._tx() as db:
            if not db.execute("SELECT 1 FROM notes WHERE id=?", (note_id,)).fetchone() and \
                    db.execute("SELECT count(*) FROM notes").fetchone()[0] >= MAX_NOTES:
                return False
            db.execute("INSERT INTO notes VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET x=excluded.x,y=excluded.y,"
                       "text=excluded.text,color=excluded.color,updated_at=excluded.updated_at", (note_id, x, y, text, color, time.time()))
        return True

    def delete_note(self, note_id):
        with self._tx() as db:
            db.execute("DELETE FROM notes WHERE id=?", (note_id,))

    def add_stroke(self, stroke_id, data):
        with self._tx() as db:
            db.execute("INSERT OR REPLACE INTO strokes VALUES(?,?,?)", (stroke_id, json.dumps(data), time.time()))
            db.execute("DELETE FROM strokes WHERE id NOT IN (SELECT id FROM strokes ORDER BY created_at DESC LIMIT ?)", (MAX_STROKES,))

    def clear_strokes(self):
        with self._tx() as db:
            db.execute("DELETE FROM strokes")

    # -- job runs ---------------------------------------------------------
    def start_run(self, job, label, requested_by):
        with self._tx() as db:
            if db.execute("SELECT 1 FROM runs WHERE status='running' AND job=?", (job,)).fetchone():
                return None
            return db.execute("INSERT INTO runs(job,label,requested_by,status,started_at) VALUES(?,?,?,'running',?)",
                              (job, label, requested_by, time.time())).lastrowid

    def finish_run(self, run_id, status, metrics=None, error=None):
        with self._tx() as db:
            db.execute("UPDATE runs SET status=?,metrics=?,error=?,finished_at=? WHERE id=?",
                       (status, json.dumps(metrics or {}), error, time.time(), run_id))

    def runs(self, limit=60):
        rows = self._all("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))
        for r in rows:
            r["metrics"] = json.loads(r["metrics"] or "{}")
        return rows

    # -- search savings ---------------------------------------------------
    def record_search(self, returned, whole):
        with self._tx() as db:
            db.execute("INSERT INTO searches VALUES(?,?,?)", (time.time(), returned, whole))

    def savings(self, days=7):
        r = self._all("SELECT count(*) n, coalesce(sum(returned_tokens),0) returned, coalesce(sum(whole_file_tokens),0) whole "
                      "FROM searches WHERE at > ?", (time.time() - days * 86400,))[0]
        # net can be negative, and is shown as such: a search that returns more than the files it points at cost tokens
        return {"days": days, "searches": r["n"], "returned_tokens": r["returned"], "whole_file_tokens": r["whole"],
                "net_tokens": r["whole"] - r["returned"]}
