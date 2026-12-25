#!/usr/bin/env python3
"""Build and query the code index behind search and the 3D map.

Build (needs git; numpy for layout; model2vec for semantic vectors, optional):
    python codeindex.py build --repo /path/to/repo --out DIR [--model DIR] [--exclude PREFIX ...]
Output: index.sqlite (FTS5 chunks), graph.json (nodes, edges, 3D positions), vectors.npy (optional).
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import math
import os
import posixpath
import re
import sqlite3
import subprocess
import threading

TEXT_EXT = {".py", ".md", ".yml", ".yaml", ".j2", ".ts", ".tsx", ".js", ".mjs", ".sh", ".tf", ".css", ".html", ".sql", ".service",
            ".timer", ".toml", ".conf", ".alloy", ".json", ".ini"}
# Never indexed, whatever the caller passes: secret stores, state, keys, vendored or generated bundles.
DENY = ["*vault.yml", "*vault.yaml", "*.tfvars", "*.tfstate*", "*.env", "*.pem", "*.key", "*.pfx", "*.p12", "*id_rsa*", "*id_ed25519*",
        "*/vendor/*", "*node_modules/*", "*package-lock.json", "*.min.js", "*countries-110m.json"]
SECRET = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\$ANSIBLE_VAULT|\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}"
                    r"|\bsk-[A-Za-z0-9_-]{20,}|\bAKIA[0-9A-Z]{16}\b|\bxox[abprs]-[A-Za-z0-9-]{10,}")
MAX_BYTES = 400_000
CHUNK_LINES = 50


def tokens(text: str) -> int:
    """Rough token estimate (4 characters per token); used for relative savings only."""
    return max(1, len(text) // 4)


def _denied(path, exclude):
    return any(fnmatch.fnmatch("/" + path, p) or fnmatch.fnmatch(path, p) for p in DENY) or \
        any(path == e or path.startswith(e.rstrip("/") + "/") for e in exclude)


def list_files(repo, exclude=()):
    out = subprocess.run(["git", "-C", repo, "ls-files", "-z"], check=True, capture_output=True).stdout.decode()
    for path in filter(None, out.split("\0")):
        full = os.path.join(repo, path)
        if _denied(path, exclude) or os.path.islink(full) or not os.path.isfile(full):
            continue
        if os.path.splitext(path)[1] not in TEXT_EXT or os.path.getsize(full) > MAX_BYTES:
            continue
        with open(full, encoding="utf-8", errors="replace") as f:
            text = f.read()
        if not SECRET.search(text):
            yield path, text


def symbols(path, text):
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return []
        return [(n.name, n.lineno, n.end_lineno) for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    pat = {".md": r"^#{1,4}\s+(.+)$", ".yml": r"^\s*- name:\s*(.+)$", ".yaml": r"^\s*- name:\s*(.+)$"}.get(
        os.path.splitext(path)[1], r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|const)\s+(\w+)")
    return [(m.group(1).strip()[:120], text.count("\n", 0, m.start()) + 1, None) for m in re.finditer(pat, text, re.M)]


def chunks(path, text):
    lines = text.splitlines()
    syms = symbols(path, text)
    for start in range(0, max(1, len(lines)), CHUNK_LINES):
        body = "\n".join(lines[start:start + CHUNK_LINES])
        if body.strip():
            end = min(start + CHUNK_LINES, len(lines))
            yield start + 1, end, " ".join(n for n, ln, _ in syms if start < ln <= end), body


def edges(files):
    """Real references only: Python imports, JS/TS imports, Ansible roles, Markdown links and literal repo paths."""
    names = set(files)
    by_module = {}
    for p in names:
        if p.endswith(".py"):
            by_module.setdefault(posixpath.basename(p)[:-3], []).append(p)
    role_main = {m.group(1): p for p in names if (m := re.search(r"roles/([^/]+)/tasks/main\.yml$", p))}
    found = set()

    def add(a, b, kind):
        if b in names and a != b:
            found.add((a, b, kind))

    for path, text in files.items():
        here = posixpath.dirname(path)
        if path.endswith(".py"):
            for m in re.finditer(r"^\s*(?:from|import)\s+\.?([\w.]+)", text, re.M):
                targets = by_module.get(m.group(1).split(".")[-1], [])
                # same directory first; an ambiguous module name elsewhere is not guessed at
                local = [t for t in targets if posixpath.dirname(t) == here]
                for t in local or (targets if len(targets) == 1 else []):
                    add(path, t, "import")
        elif path.endswith((".ts", ".tsx", ".js", ".mjs")):
            for m in re.finditer(r"""(?:from|import)\s*\(?\s*['"]([@.][^'"]*)['"]""", text):
                ref = m.group(1)
                base = posixpath.normpath(posixpath.join(path.split("/app/")[0].split("/components/")[0].split("/lib/")[0], ref[2:])
                                          if ref.startswith("@/") else posixpath.join(here, ref))
                for ext in ("", ".ts", ".tsx", ".js", ".mjs", "/index.ts", "/index.tsx"):
                    add(path, base + ext, "import")
        elif path.endswith((".yml", ".yaml")):
            for m in re.finditer(r"^\s*-\s+(?:role:\s*)?([a-z][a-z0-9_]+)\s*$", text, re.M):
                if m.group(1) in role_main and "/roles/" not in path:
                    add(path, role_main[m.group(1)], "role")
            role = re.match(r"(.*roles/[^/]+)/tasks/", path)
            if role:
                for m in re.finditer(r"src:\s*[\"']?([\w./-]+)", text):
                    for sub in ("files", "templates"):
                        add(path, f"{role.group(1)}/{sub}/{m.group(1)}", "deploys")
        for m in re.finditer(r"(?<![\w/.-])((?:[\w.-]+/)+[\w.-]+\.\w{1,8})", text) if path.endswith((".md", ".sh", ".yml")) else ():
            add(path, m.group(1), "mentions")
    return sorted(found)


def group_of(path):
    parts = path.split("/")
    if len(parts) > 3 and parts[1] == "roles":
        return "/".join(parts[:3])
    return "/".join(parts[:2]) if len(parts) > 2 else parts[0] if len(parts) > 1 else "(root)"


def layout(nodes, edge_ids):
    """Deterministic 3D positions: groups on a sphere, files on a shell around their group, linked files pulled together."""
    import numpy as np
    groups = sorted({n["group"] for n in nodes})
    counts = {g: sum(1 for n in nodes if n["group"] == g) for g in groups}
    golden, radius = math.pi * (3 - math.sqrt(5)), 60 + 9 * math.sqrt(len(groups))
    centre = {}
    for i, g in enumerate(groups):
        y = 1 - 2 * (i + .5) / len(groups)
        r = math.sqrt(1 - y * y)
        centre[g] = np.array([math.cos(golden * i) * r, y, math.sin(golden * i) * r]) * radius
    pos, seen = np.zeros((len(nodes), 3)), dict.fromkeys(groups, 0)
    for i, n in enumerate(nodes):
        k, total = seen[n["group"]], counts[n["group"]]
        seen[n["group"]] += 1
        y = 1 - 2 * (k + .5) / total
        r = math.sqrt(max(0, 1 - y * y))
        shell = 2.6 * total ** (1 / 2.4)
        pos[i] = centre[n["group"]] + np.array([math.cos(golden * k) * r, y, math.sin(golden * k) * r]) * shell
    if edge_ids:
        home, e = pos.copy(), np.array(edge_ids)
        degree = np.maximum(np.bincount(e.ravel(), minlength=len(nodes)), 1)[:, None]
        for _ in range(40):
            pull = np.zeros_like(pos)
            d = pos[e[:, 1]] - pos[e[:, 0]]
            np.add.at(pull, e[:, 0], d)
            np.add.at(pull, e[:, 1], -d)
            pos += .03 * pull / degree + .1 * (home - pos)
    return pos.round(2).tolist()


def build(repo, out, model_dir=None, exclude=()):
    os.makedirs(out, exist_ok=True)
    files = dict(list_files(repo, exclude))
    paths = sorted(files)
    index = {p: i for i, p in enumerate(paths)}
    tmp = os.path.join(out, "index.sqlite.new")
    if os.path.exists(tmp):
        os.unlink(tmp)
    db = sqlite3.connect(tmp)
    db.executescript("CREATE TABLE files(path TEXT PRIMARY KEY, tokens INTEGER, lines INTEGER);"
                     "CREATE TABLE chunks(id INTEGER PRIMARY KEY, path TEXT, start INTEGER, end INTEGER, symbols TEXT, body TEXT);"
                     "CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);"
                     "CREATE VIRTUAL TABLE fts USING fts5(path, symbols, body, content='chunks', content_rowid='id', tokenize=\"unicode61 tokenchars '_'\");")
    docs = []
    for p in paths:
        db.execute("INSERT INTO files VALUES(?,?,?)", (p, tokens(files[p]), files[p].count("\n") + 1))
        for start, end, syms, body in chunks(p, files[p]):
            db.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?)", (len(docs), p, start, end, syms, body))
            docs.append(f"{p} {syms}\n{body}")
    db.execute("INSERT INTO fts(fts) VALUES('rebuild')")
    commit = subprocess.run(["git", "-C", repo, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    stamp = subprocess.run(["git", "-C", repo, "log", "-1", "--format=%cI"], capture_output=True, text=True, check=True).stdout.strip()
    db.executemany("INSERT INTO meta VALUES(?,?)", [("commit", commit), ("commit_time", stamp)])
    db.commit()
    db.close()
    found = edges(files)
    nodes = [{"path": p, "group": group_of(p), "lines": files[p].count("\n") + 1} for p in paths]
    ids = [[index[a], index[b]] for a, b, _ in found]
    # prose that mentions a path is a reference, but it should not drag the clusters into each other
    for n, xyz in zip(nodes, layout(nodes, [i for i, (_, _, k) in zip(ids, found) if k != "mentions"])):
        n["pos"] = xyz
    graph = {"commit": commit, "commit_time": stamp, "nodes": nodes, "edges": [[*i, k] for i, (_, _, k) in zip(ids, found)]}
    with open(os.path.join(out, "graph.json"), "w") as f:
        json.dump(graph, f, separators=(",", ":"))
    vec = os.path.join(out, "vectors.npy")
    if model_dir:
        import numpy as np
        from model2vec import StaticModel
        v = StaticModel.from_pretrained(model_dir).encode(docs).astype("float32")
        v /= np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)
        np.save(vec, v.astype("float16"))
    elif os.path.exists(vec):
        os.unlink(vec)  # vectors from an older build would point at the wrong chunks
    os.replace(tmp, os.path.join(out, "index.sqlite"))
    return {"files": len(paths), "chunks": len(docs), "edges": len(found), "semantic": bool(model_dir), "commit": commit}


class CodeIndex:
    def __init__(self, directory, model_dir=None):
        self.dir, self.model_dir = directory, model_dir
        self._lock = threading.RLock()
        self._db = self._vectors = self._model = None
        self._stamp = None
        self.meta = {}

    def _open(self):
        path = os.path.join(self.dir or "", "index.sqlite")
        if not self.dir or not os.path.exists(path):
            return False
        stamp = os.stat(path).st_mtime_ns
        if stamp != self._stamp:  # a new build was deployed
            if self._db:
                self._db.close()  # or every reload would pin the replaced file on disk
            self._db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
            self.meta = dict(self._db.execute("SELECT key,value FROM meta"))
            self._vectors, vec = None, os.path.join(self.dir, "vectors.npy")
            if self.model_dir and os.path.exists(vec):
                import numpy as np
                from model2vec import StaticModel
                v = np.load(vec).astype("float32")
                if len(v) == self._db.execute("SELECT count(*) FROM chunks").fetchone()[0]:
                    self._model = self._model or StaticModel.from_pretrained(self.model_dir)
                    self._vectors = v
            self._stamp = stamp
        return True

    def graph_path(self):
        p = os.path.join(self.dir or "", "graph.json")
        return p if self.dir and os.path.exists(p) else None

    def search(self, query, k=8):
        words = re.findall(r"\w+", query)[:16]
        with self._lock:
            if not words or not self._open():
                return {"results": [], "semantic": False, "meta": self.meta, "returned_tokens": 0, "whole_file_tokens": 0}
            score = {}
            # reciprocal rank fusion of exact and semantic hits
            match = " OR ".join(f'"{w}"' + ("*" if len(w) > 3 else "") for w in words)
            for rank, (cid,) in enumerate(self._db.execute(
                    "SELECT rowid FROM fts WHERE fts MATCH ? ORDER BY bm25(fts, 4.0, 6.0, 1.0) LIMIT 60", (match,))):
                score[cid] = [1 / (20 + rank), "exact"]
            if self._vectors is not None:
                import numpy as np
                q = self._model.encode([query])[0].astype("float32")
                sims = self._vectors @ (q / max(float(np.linalg.norm(q)), 1e-9))
                for rank, cid in enumerate(np.argsort(-sims)[:60].tolist()):
                    if cid in score:
                        score[cid] = [score[cid][0] + 1 / (20 + rank), "both"]
                    else:
                        score[cid] = [1 / (20 + rank), "semantic"]
            out, per_file, whole = [], {}, 0
            for cid, (s, how) in sorted(score.items(), key=lambda kv: -kv[1][0]):
                path, start, end, syms, body = self._db.execute(
                    "SELECT path,start,end,symbols,body FROM chunks WHERE id=?", (cid,)).fetchone()
                if per_file.get(path, 0) >= 2:
                    continue
                if path not in per_file:
                    whole += self._db.execute("SELECT tokens FROM files WHERE path=?", (path,)).fetchone()[0]
                per_file[path] = per_file.get(path, 0) + 1
                out.append({"path": path, "start": start, "end": end, "symbols": syms, "body": body, "match": how, "score": round(s, 4)})
                if len(out) >= k:
                    break
            return {"results": out, "semantic": self._vectors is not None, "meta": self.meta,
                    "returned_tokens": sum(tokens(r["body"]) for r in out), "whole_file_tokens": whole}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["build"])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model")
    ap.add_argument("--exclude", action="append", default=[])
    a = ap.parse_args()
    print(json.dumps(build(a.repo, a.out, a.model, a.exclude)))
