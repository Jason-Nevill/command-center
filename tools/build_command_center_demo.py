#!/usr/bin/env python3
"""Build the serverless Command Center demo: the real web app plus fictional data (demo.json).

  python3 tools/build_command_center_demo.py OUT_DIR        (needs numpy)
"""
import json
import random
import shutil
import sys
import time
from pathlib import Path

FILES = Path(__file__).resolve().parent.parent / "ansible/roles/vik_command_center/files"
if not FILES.is_dir():  # the public repository keeps the app at its root
    FILES = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FILES))
from command_center import codeindex, jobs  # noqa: E402
from command_center.demo_data import build  # noqa: E402

AREAS = {"api/routes": ("py", 46), "api/models": ("py", 38), "api/services": ("py", 52), "worker/jobs": ("py", 40), "worker/queue": ("py", 18),
         "web/components": ("tsx", 96), "web/pages": ("tsx", 44), "web/hooks": ("ts", 30), "infra/roles": ("yml", 64), "infra/network": ("tf", 26),
         "monitoring/rules": ("yml", 34), "docs/guides": ("md", 48), "docs/decisions": ("md", 28), "tests/api": ("py", 58), "tests/web": ("ts", 42)}
USES = {"api/routes": ["api/services", "api/models"], "api/services": ["api/models", "worker/queue"], "worker/jobs": ["worker/queue", "api/services"],
        "web/pages": ["web/components", "web/hooks"], "web/components": ["web/hooks"], "tests/api": ["api/routes", "api/services"],
        "tests/web": ["web/components"], "docs/guides": ["infra/roles", "api/routes"], "infra/roles": ["infra/network"], "monitoring/rules": ["worker/jobs"]}
WORDS = ("account alert archive audit backup billing cache cart catalog checkout cluster config contact coupon customer deploy device digest email "
         "event export feature feed filter health history image import index inventory invoice item job label ledger limit login media message metric "
         "network notice order page partner payment plan policy price product profile project queue quota rate receipt region release report restore "
         "retry review role route rule schedule search secret session setting shipment signal stock store subscription summary sync tag task team "
         "template thumbnail ticket timer token trace upload user vendor version volume webhook window worker").split()
SNIPPETS = [
    ("api/services/restore.py", "restore_backup verify_restore", 'def restore_backup(snapshot, target):\n    """Restore into a scratch volume first; swap only after it verifies."""\n    scratch = target.with_suffix(".restoring")\n    snapshot.copy_to(scratch)\n    if not verify_restore(scratch, snapshot.checksum):\n        scratch.remove()\n        raise RestoreError("checksum mismatch, the live volume was not touched")\n    scratch.swap_with(target)', 900),
    ("api/routes/login.py", "login rate_limit", 'LIMIT = RateLimit(attempts=5, per=timedelta(minutes=10))\n\n@router.post("/login")\nasync def login(form: LoginForm, client: Client):\n    if not LIMIT.allow(client.address):\n        raise TooManyAttempts(retry_after=LIMIT.reset(client.address))\n    return await sessions.start(form)', 640),
    ("worker/jobs/thumbnail.py", "make_thumbnail", 'def make_thumbnail(image, width=480):\n    """Never enlarge: a small original stays as it is."""\n    if image.width <= width:\n        return image\n    return image.resize((width, round(image.height * width / image.width)))', 420),
    ("infra/roles/deploy.yml", "health check rollback", "- name: Release the new version\n  release: { version: '{{ version }}' }\n\n- name: Health check\n  uri: { url: 'http://localhost/health' }\n  register: health\n  retries: 10\n\n- name: Roll back a failed deployment\n  release: { version: '{{ previous }}' }\n  when: health is failed", 380),
    ("monitoring/rules/disk.yml", "DiskAlmostFull", "alert: DiskAlmostFull\nexpr: disk_used_ratio > 0.85\nfor: 10m\nannotations:\n  summary: '{{ host }} has less than 15% free'", 210),
    ("web/pages/checkout.tsx", "Checkout", "export function Checkout() {\n  const cart = useCart();\n  const pay = usePayment({ onError: showInline });\n  if (cart.isEmpty) return <EmptyCart />;\n  return <CheckoutForm items={cart.items} onSubmit={pay.start} busy={pay.busy} />;\n}", 1500),
    ("docs/guides/backups.md", "How to restore a backup", "## How to restore a backup\n\n1. Pick the snapshot by date.\n2. Restore it next to the live volume, never over it.\n3. Compare checksums, then swap.\n\nA backup that has not been restored is a hope, not a backup.", 700),
]


def demo():
    rnd, now = random.Random(8), time.time()
    files, names = [], {}
    for area, (ext, count) in AREAS.items():
        # the snippet files belong on the map too
        fixed = [p for p, *_ in SNIPPETS if p.startswith(area + "/")]
        stems = rnd.sample([w for w in WORDS if f"{area}/{w}.{ext}" not in fixed], min(count, len(WORDS) - 2) - len(fixed))
        names[area] = fixed + [f"{area}/{s}.{ext}" for s in stems]
        files += names[area]
    index = {p: i for i, p in enumerate(files)}
    links = set()
    for area, targets in USES.items():
        for p in names[area]:
            for t in targets:
                for q in rnd.sample(names[t], rnd.choice((0, 1, 1, 2, 3))):
                    links.add((index[p], index[q]))
    links = sorted(links)
    nodes = [{"path": p, "group": p.rsplit("/", 1)[0], "lines": int(rnd.lognormvariate(4.4, .8)) + 5} for p in files]
    for n, xyz in zip(nodes, codeindex.layout(nodes, [list(x) for x in links])):
        n["pos"] = xyz
    data = build(now)
    for host in data["fleet"]:
        host["checked_at"] = now - 60
    lease = lambda i, agent, paths, task: {"id": i, "agent": agent, "paths": paths, "repo": "sample", "task": task, "created_at": now - 900, "expires_at": now + 2700}  # noqa: E731
    runs = [{"id": i, "job": j, "label": m, "requested_by": who, "status": "completed", "metrics": v, "started_at": now - s - 9, "finished_at": now - s}
            for i, j, m, who, v, s in ((14, "model-speed", "local-coder:32b", "claude", {"tokens_per_s": 41.8, "load_s": 6.1, "first_token_s": .4}, 900),
                                       (13, "search-speed", None, "Riley", {"p50_ms": 4.1, "p95_ms": 9.7, "avg_tokens_saved": 5210}, 2400),
                                       (12, "model-speed", "local-coder:32b", "claude", {"tokens_per_s": 29.4, "load_s": 9.8, "first_token_s": .7}, 5400),
                                       (11, "search-speed", None, "Riley", {"p50_ms": 7.9, "p95_ms": 21.3, "avg_tokens_saved": 4480}, 9000))]
    state = {**data, "warnings": [], "source": "demo", "fetched_at": now, "leases": [lease(7, "claude", ["web/pages/checkout.tsx", "web/hooks"], "103"), lease(8, "codex", ["api/routes"], "104")],
             "handoffs": [{"id": 3, "from_agent": "claude", "to_agent": "codex", "task": "106", "message": "Renewal works. Please check what happens when the clock is wrong.", "created_at": now - 1500, "acked_at": None}],
             "runs": runs, "savings": {"days": 7, "searches": 212, "returned_tokens": 418_000, "whole_file_tokens": 1_390_000, "net_tokens": 972_000}}
    return {"built_at": now, "state": state, "graph": {"commit": "sample", "commit_time": "", "nodes": nodes, "edges": [[a, b, "import"] for a, b in links]},
            "chunks": [{"path": p, "start": 1, "end": b.count("\n") + 1, "symbols": s, "body": b, "file_tokens": t} for p, s, b, t in SNIPPETS],
            "config": {"title": "Command Center", "source": "demo", "voice": True, "assistant": "Vik", "repo": "sample", "links": [], "jobs": jobs.catalog(), "quiet_hours": "", "tz": "UTC", "room_limit": 8},
            "board": {"cards": {}, "notes": [{"id": "n1", "x": 30, "y": 330, "text": "This is a demo with made-up data. Drag anything, open windows, press Ctrl K.", "color": "#ffe08a"}], "strokes": []}}


def main(out):
    out = Path(out)
    if out.exists():
        if not (out / "demo.json").exists():
            sys.exit(f"{out} exists and is not an earlier demo build; not touching it")
        shutil.rmtree(out)
    shutil.copytree(FILES / "web", out)
    page = out / "index.html"
    page.write_text(page.read_text().replace('<html lang="en">', '<html lang="en" data-static>'))
    (out / "demo.json").write_text(json.dumps(demo(), separators=(",", ":")))
    print(f"demo written to {out}")


if __name__ == "__main__":
    main(sys.argv[1]) if len(sys.argv) == 2 else sys.exit(__doc__)
