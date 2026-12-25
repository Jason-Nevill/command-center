#!/usr/bin/env python3
"""vcc - Command Center from a terminal or an agent (stdlib only).

  vcc.py tasks [LANE]                     search "words"            fleet
  vcc.py lock PATH... [--task N]          locks                     unlock ID
  vcc.py run -- COMMAND ...               lock --paths, run the command, always unlock
  vcc.py handoff TO "message"             inbox
  vcc.py check-staged                     used by tools/git-hooks/pre-commit

Who you are: --agent, else $VCC_AGENT, else git's user.name. Server: $VCC_URL (default: the address in vcc.url beside this file, else http://127.0.0.1:8094).
Exit codes: 0 fine, 1 error, 3 somebody else holds the path.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request


def _default_url():
    try:
        with open(os.path.join(os.path.dirname(os.path.realpath(__file__)), "vcc.url"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "http://127.0.0.1:8094"


URL = os.environ.get("VCC_URL", _default_url()).rstrip("/")
CONFLICT = 3


def call(path, body=None, method=None, timeout=10):
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"},
                                 method=method or ("GET" if body is None else "POST"))
    try:
        # the lab's services are never reached through the internet proxy
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.load(exc)
        except ValueError:
            return exc.code, {"detail": str(exc)}


def fetch(path, key=None, body=None):
    """The answer itself. Anything but a usable 200 is an error, not a traceback."""
    code, d = call(path, body)
    if code != 200:
        raise OSError(f"HTTP {code}: {d.get('detail') if isinstance(d, dict) else d}")
    if key is None:
        return d
    if not isinstance(d, dict) or key not in d:
        raise OSError(f"unexpected answer: {str(d.get('error', d) if isinstance(d, dict) else d)[:300]}")
    return d[key]


def unlock(lease_id, agent):
    code, d = call(f"/api/leases/{lease_id}?" + urllib.parse.urlencode({"agent": agent}), method="DELETE")
    return None if code == 200 else (isinstance(d, dict) and d.get("detail")) or f"HTTP {code}"


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False).stdout


def whoami(explicit=None):
    name = explicit or os.environ.get("VCC_AGENT") or git("config", "user.name").strip() or "unknown"
    return re.sub(r"[^\w.:-]+", "-", name)[:64]


def show_conflicts(conflicts):
    for c in conflicts:
        task = f" for task {c['task']}" if c.get("task") else ""
        print(f"{c['agent']} holds {', '.join(c['paths'])}{task} (lock {c['lease_id']})", file=sys.stderr)


def lock(agent, paths, task=None, ttl=3600):
    code, d = call("/api/leases", {"agent": agent, "paths": paths, "task": task, "branch": git("branch", "--show-current").strip() or None, "ttl_seconds": ttl})
    if code == 409:
        show_conflicts(d["conflicts"])
        return None, CONFLICT
    if code != 201:
        print(f"could not lock: {d.get('detail')}", file=sys.stderr)
        return None, 1
    return d, 0


def check_staged(agent):
    """Refuse a commit that touches files another agent has locked. An unreachable server warns and allows: a lock service must not stop work."""
    paths = [p for p in git("diff", "--cached", "--name-only", "--no-renames", "-z").split("\0") if p]
    if not paths:
        return 0
    found = []
    try:
        for i in range(0, len(paths), 200):
            code, d = call("/api/leases/check", {"agent": agent, "paths": paths[i:i + 200]}, timeout=4)
            if code != 200:
                raise OSError(d.get("detail"))
            found += d["conflicts"]
    except (OSError, ValueError) as exc:
        print(f"warning: file locks were not checked ({exc})", file=sys.stderr)
        return 0
    if found:
        print(f"Commit stopped: {agent} is changing files somebody else has locked.", file=sys.stderr)
        show_conflicts(found)
        print("Wait for them, hand the work over, or commit with --no-verify if you are sure.", file=sys.stderr)
        return CONFLICT
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("tasks").add_argument("lane", nargs="?")
    sub.add_parser("search").add_argument("query", nargs="+")
    for c in ("fleet", "locks", "inbox", "check-staged"):
        sub.add_parser(c)
    p = sub.add_parser("lock")
    p.add_argument("paths", nargs="+")
    p.add_argument("--task")
    p.add_argument("--minutes", type=int, default=60)
    sub.add_parser("unlock").add_argument("id", type=int)
    p = sub.add_parser("run")
    p.add_argument("--paths", nargs="+", required=True)
    p.add_argument("--task")
    p.add_argument("--minutes", type=int, default=120)
    p.add_argument("command", nargs=argparse.REMAINDER)
    p = sub.add_parser("handoff")
    p.add_argument("to")
    p.add_argument("message")
    a = ap.parse_args(argv)
    agent = whoami(a.agent)
    if a.cmd == "check-staged":
        return check_staged(agent)
    try:
        if a.cmd == "tasks":
            for t in fetch("/api/state", "tasks"):
                if t["lane"] == a.lane or (a.lane is None and t["lane"] != "shipped"):
                    print(f"#{t['id']:<6}{t['lane']:<11}{t['owner'] or '-':<16}{t['title']}")
        elif a.cmd == "search":
            for r in fetch("/api/search?" + urllib.parse.urlencode({"q": " ".join(a.query)}), "results"):
                print(f"\n{r['path']}:{r['start']}-{r['end']}\n{r['body']}")
        elif a.cmd == "fleet":
            for h in fetch("/api/state", "fleet"):
                print(f"{h['name']:<24}{h['health'] or 'unknown':<10}{h['detail'] or ''}")
        elif a.cmd == "locks":
            for x in fetch("/api/leases"):
                print(f"{x['id']:<6}{x['agent']:<16}{', '.join(x['paths'])}")
        elif a.cmd == "lock":
            got, code = lock(agent, a.paths, a.task, a.minutes * 60)
            if got:
                print(got["id"])
            return code
        elif a.cmd == "unlock":
            problem = unlock(a.id, agent)
            if problem:
                print(problem, file=sys.stderr)
                return 1
        elif a.cmd == "run":
            command = a.command[1:] if a.command[:1] == ["--"] else a.command
            if not command:
                ap.error("run needs a command after --")
            got, code = lock(agent, a.paths, a.task, a.minutes * 60)
            if not got:
                return code
            try:
                return subprocess.run(command, check=False, env={**os.environ, "VCC_AGENT": agent}).returncode
            finally:
                try:  # the command's own exit code is what matters to the caller
                    problem = unlock(got["id"], agent)
                except (OSError, ValueError) as exc:
                    problem = exc
                if problem:
                    print(f"warning: lock {got['id']} was not released ({problem}); run: vcc.py unlock {got['id']}", file=sys.stderr)
        else:  # handoffs go through the same MCP tools the agents use
            name, args = ("handoff_inbox", {"agent": agent}) if a.cmd == "inbox" else (
                "handoff_post", {"from_agent": agent, "to_agent": a.to, "message": a.message})
            d = fetch("/mcp", "result", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
            print(d["content"][0]["text"])
            return 1 if d.get("isError") else 0
    except (OSError, ValueError) as exc:
        print(f"Command Center at {URL} did not answer properly: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
