"""Your own data from one JSON file. Run with CC_SOURCE=examples.json_source:JsonSource CC_JSON=/data/lab.json

The file holds the same keys as the sample data (see command_center/demo_data.py): tasks, inbox, agents, activity, fleet.
"""
import json
import time
from pathlib import Path

from command_center.sources import lane_for


class JsonSource:
    name = "live"

    def __init__(self, env):
        self.path = Path(env["CC_JSON"])

    def snapshot(self):
        data = {"tasks": [], "inbox": [], "agents": [], "activity": [], "fleet": [], "warnings": []}
        try:
            data.update(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            data["warnings"].append(f"could not read {self.path.name}: {exc}")
        return data

    def update_task(self, task_id, fields, actor):
        data = self.snapshot()
        for t in data["tasks"]:
            if t["id"] == str(task_id):
                if "status" in fields:
                    t["status"], t["lane"] = fields["status"], lane_for(fields["status"], fields.get("wait_state", "ready"))
                if fields.get("note"):
                    t["notes"] = f"{t.get('notes') or ''}\n[{actor}] {fields['note']}".strip()
                data["inbox"] = [i for i in data["inbox"] if i.get("task_id") != t["id"] or t["lane"] == "needs_you"]
                t["updated_at"] = time.time()
                data.pop("warnings")
                self.path.write_text(json.dumps(data, indent=1), encoding="utf-8")
                return t
        return None

    def refresh_fleet(self):
        return {"hosts": len(self.snapshot()["fleet"])}
