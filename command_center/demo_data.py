"""Fictional sample data: a made-up team, made-up tasks, RFC 5737 documentation addresses."""


def build(now):
    def task(i, title, lane, owner, priority="normal", **kw):
        status = {"needs_you": "held", "in_flight": "open", "review": "open", "backlog": "open", "shipped": "done"}[lane]
        return {"id": str(i), "title": title, "lane": lane, "status": status, "owner": owner, "priority": priority, "description": "",
                "notes": "", "next_step": "", "blocker": "", "wait_state": "ready", "review_status": "unreviewed", "merge_status": "none",
                "deploy_status": "undeployed", "verification_status": "unverified", "pr_url": None, "updated_at": now - i * 700, **kw}

    tasks = [
        task(101, "Approve the new backup retention policy", "needs_you", "operator", "high", next_step="Pick 14 or 30 days",
             description="Two options were drafted. Thirty days costs about 200 GB more."),
        task(102, "Pick a name for the staging domain", "needs_you", "operator"),
        task(103, "Speed up the checkout page", "in_flight", "claude", "high", description="Target: under 1.5 s on a slow phone."),
        task(104, "Add rate limits to the public API", "in_flight", "codex"),
        task(105, "Rewrite the login error messages", "in_flight", "gemini", "low"),
        task(106, "Rotate certificates automatically", "review", "claude", review_status="in_review", merge_status="draft"),
        task(107, "Health checks for the queue worker", "review", "codex"),
        task(108, "Move thumbnails to object storage", "backlog", "gemini"),
        task(109, "Dark mode for the docs site", "backlog", "claude", "low"),
        task(110, "Alert when a disk passes 85%", "backlog", "codex"),
        task(111, "Nightly restore test", "shipped", "claude", deploy_status="deployed", verification_status="verified"),
        task(112, "One-click rollback", "shipped", "gemini", deploy_status="deployed", verification_status="verified"),
        task(113, "Structured logs everywhere", "shipped", "codex", deploy_status="deployed", verification_status="verified"),
    ]
    hosts = [("node-a", "ok"), ("node-b", "ok"), ("gpu-01", "ok"), ("db-01", "ok"), ("web-01", "ok"), ("web-02", "warn"), ("backup-01", "ok"),
             ("dns-01", "ok"), ("dns-02", "ok"), ("chat-01", "ok"), ("monitor-01", "ok"), ("runner-01", "critical")]
    fleet = [{"name": n, "address": f"192.0.2.{10 + i}", "online": h != "critical", "health": h, "monitored": True, "secured": i % 5 != 4,
              "detail": {"ok": None, "warn": "Disk 86% full", "critical": "No response for 4 minutes"}[h], "checked_at": now - 60}
             for i, (n, h) in enumerate(hosts)]
    agents = [
        {"name": "claude", "usage": {"cycle": {"remaining": 72, "at": now - 900}, "weekly": {"remaining": 64, "at": now - 900}},
         "score": {"merged": 41, "approved": 88, "changes_requested": 37}, "last": {"status": "completed", "pr": 218, "at": now - 340}},
        {"name": "codex", "usage": {"cycle": {"remaining": 38, "at": now - 900}, "weekly": {"remaining": 55, "at": now - 900}},
         "score": {"merged": 29, "approved": 61, "changes_requested": 74}, "last": {"status": "running", "pr": 219, "at": now - 45}},
        {"name": "gemini", "usage": {"cycle": {"remaining": 91, "at": now - 900}, "weekly": {"remaining": 80, "at": now - 900}},
         "score": {"merged": 22, "approved": 70, "changes_requested": 31}, "last": {"status": "completed", "pr": 217, "at": now - 1900}},
    ]
    activity = [("codex", 45, "started a review of PR #219"), ("claude", 340, "approved PR #218"), ("deploy", 600, "PR #216 deployed: One-click rollback"),
                ("monitor", 1200, "web-02: disk 86% full"), ("gemini", 1900, "asked for changes on PR #217"), ("claude", 2600, "opened PR #218")]
    inbox = [{"kind": "task", "task_id": t["id"], "title": t["title"], "priority": t["priority"], "at": t["updated_at"],
              "detail": t["next_step"] or t["description"]} for t in tasks if t["lane"] == "needs_you"]
    inbox.append({"kind": "execution", "ref": 31, "title": "Execution #31 from monitor", "detail": "Restart the queue worker on runner-01.",
                  "priority": "high", "at": now - 240})
    return {"tasks": tasks, "fleet": fleet, "agents": agents, "inbox": inbox,
            "activity": [{"who": w, "at": now - s, "text": t} for w, s, t in activity],
            "models": {"models": [{"name": "local-small:3b", "size_gb": 2.0, "loaded": True}, {"name": "local-coder:32b", "size_gb": 19.9, "loaded": False}]}}
