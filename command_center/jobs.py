"""Jobs that can be started from the UI or MCP. A fixed allowlist: nothing a caller sends ever becomes a command line."""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

BENCH_PROMPT = "Explain in about 150 words why backups must be tested by restoring them."


def in_quiet_hours(spec, tz, now=None):
    """spec '22-7' means 22:00 up to 07:00 local time; an empty string turns quiet hours off."""
    if not spec:
        return False
    start, end = (int(x) for x in spec.split("-"))
    hour = (now or datetime.now(ZoneInfo(tz))).hour
    return start <= hour < end if start < end else hour >= start or hour < end


def fleet_refresh(ctx, label):
    t = time.time()
    result = ctx.source.refresh_fleet()
    return {"seconds": round(time.time() - t, 2), **{k: v for k, v in result.items() if isinstance(v, (int, float))}}


def search_speed(ctx, label):
    queries = ["restore a backup", "rate limit", "login error message", "deploy rollback", "certificate renewal"] * 4
    times, saved = [], 0
    for q in queries:
        t = time.perf_counter()
        r = ctx.index.search(q, 8)
        times.append((time.perf_counter() - t) * 1000)
        saved += r["whole_file_tokens"] - r["returned_tokens"]
    if not ctx.index.meta:
        raise RuntimeError("no code index is installed")
    times.sort()
    return {"p50_ms": round(times[len(times) // 2], 1), "p95_ms": round(times[int(len(times) * .95) - 1], 1),
            "avg_tokens_saved": saved // len(queries)}


def model_speed(ctx, label):
    if ctx.demo:
        time.sleep(1.5)
        return {"tokens_per_s": round(60 + time.time() % 25, 1), "first_token_s": .3, "load_s": 1.2}
    model = label or ctx.bench_model
    known = {m["name"] for m in ctx.source.snapshot()["models"].get("models", [])}
    if model not in known:
        raise ValueError(f"unknown model {model!r}")
    body = json.dumps({"model": model, "prompt": BENCH_PROMPT, "stream": False, "options": {"num_predict": 220, "temperature": 0, "seed": 7}})
    req = urllib.request.Request(ctx.ollama_url + "/api/generate", body.encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:  # noqa: S310 - operator-configured base URL
        d = json.load(r)
    return {"tokens_per_s": round(d["eval_count"] / (d["eval_duration"] / 1e9), 1), "load_s": round(d.get("load_duration", 0) / 1e9, 2),
            "first_token_s": round(d.get("prompt_eval_duration", 0) / 1e9, 2)}


JOBS = {
    "fleet-refresh": {"run": fleet_refresh, "title": "Refresh fleet status", "help": "Checks every host again.", "heavy": False, "better": {"seconds": "lower"}},
    "search-speed": {"run": search_speed, "title": "Code search benchmark", "help": "20 searches; median and 95th percentile time.", "heavy": False,
                     "better": {"p50_ms": "lower", "p95_ms": "lower", "avg_tokens_saved": "higher"}},
    "model-speed": {"run": model_speed, "title": "Local model benchmark", "help": "Loads the chosen model on the GPU and measures tokens per second. "
                    "This can unload the model that is running now.", "heavy": True, "takes_model": True,
                    "better": {"tokens_per_s": "higher", "load_s": "lower", "first_token_s": "lower"}},
}


def catalog():
    return [{"name": k, **{f: v for f, v in j.items() if f != "run"}} for k, j in JOBS.items()]
