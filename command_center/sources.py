"""Where the data comes from: DemoSource is self-contained; load_source() plugs in your own (see its docstring)."""
from __future__ import annotations

import importlib
import time

LANES = ("needs_you", "in_flight", "review", "backlog", "shipped")
GATED = {"waiting_approval", "human_gated", "held"}


ACTIONS = {
    "approve": {"status": "open", "wait_state": "ready"},
    "hold": {"status": "held"},
    "done": {"status": "done"},
    "cancel": {"status": "cancelled"},
}


def lane_for(status, wait_state, dispatch=None, merge=None):
    if status == "done":
        return "shipped"
    if status in ("held", "blocked") or wait_state in GATED:
        return "needs_you"
    if dispatch == "running":
        return "in_flight"
    if merge in ("draft", "open") or wait_state in ("waiting_review", "in_review", "waiting_deployment", "waiting_verification"):
        return "review"
    return "backlog"


class SourceError(Exception):
    pass


class DemoSource:
    """Fictional data. Every name, number and address here is made up."""
    name = "demo"

    def __init__(self):
        from .demo_data import build
        self.data = build(time.time())

    def snapshot(self):
        return {**self.data, "warnings": []}

    def update_task(self, task_id, fields, actor):
        for t in self.data["tasks"]:
            if t["id"] == str(task_id):
                if "status" in fields:
                    t["status"] = fields["status"]
                    t["lane"] = lane_for(fields["status"], "ready")
                    self.data["tasks"] = [x for x in self.data["tasks"] if x["status"] != "cancelled"]
                if fields.get("note"):
                    t["notes"] = (t["notes"] + "\n" if t["notes"] else "") + f"[{actor}] {fields['note']}"
                self.data["inbox"] = [i for i in self.data["inbox"] if i.get("task_id") != t["id"] or t["lane"] == "needs_you"]
                return t
        return None

    def refresh_fleet(self):
        now = time.time()
        for h in self.data["fleet"]:
            h["checked_at"] = now
        return {"hosts": len(self.data["fleet"])}


def load_source(name, env):
    """"demo", or "module:Class" for your own. The class is called with the environment and needs a `name` plus
    snapshot(), update_task(task_id, fields, actor) and refresh_fleet(), returning what DemoSource returns."""
    if name == "demo":
        return DemoSource()
    module, _, cls = name.partition(":")
    if not cls:
        raise ValueError(f'CC_SOURCE must be "demo" or "module:Class", not {name!r}')
    return getattr(importlib.import_module(module), cls)(env)
