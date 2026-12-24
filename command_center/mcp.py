"""Model Context Protocol endpoint (Streamable HTTP, stateless, JSON responses) so every agent shares the same board, locks and search."""
from __future__ import annotations

import json

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_S = {"type": "string"}


def _tool(name, description, props, required=(), read_only=False):
    return {"name": name, "description": description, "annotations": {"readOnlyHint": read_only},
            "inputSchema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}}


TOOLS = [
    _tool("task_list", "List tasks on the board. Lanes: needs_you, in_flight, review, backlog, shipped.",
          {"lane": _S, "owner": _S}, read_only=True),
    _tool("task_note", "Append a note to a task.", {"task_id": _S, "agent": _S, "note": _S}, ("task_id", "agent", "note")),
    _tool("lease_acquire", "Lock files or directories before editing them. Fails and names the holder if another agent has an overlapping path. "
          "Paths are repo-relative; no globs. Release the lease when done.",
          {"agent": _S, "paths": {"type": "array", "items": _S, "minItems": 1}, "repo": _S, "task": _S, "branch": _S,
           "ttl_seconds": {"type": "integer", "minimum": 30, "maximum": 28800}}, ("agent", "paths")),
    _tool("lease_renew", "Extend a lease you hold.", {"agent": _S, "lease_id": {"type": "integer"}, "ttl_seconds": {"type": "integer"}}, ("agent", "lease_id")),
    _tool("lease_release", "Release a lease you hold.", {"agent": _S, "lease_id": {"type": "integer"}}, ("agent", "lease_id")),
    _tool("lease_list", "Show active leases.", {"repo": _S}, read_only=True),
    _tool("handoff_post", "Hand work to another agent or a person.", {"from_agent": _S, "to_agent": _S, "message": _S, "task": _S},
          ("from_agent", "to_agent", "message")),
    _tool("handoff_inbox", "Read handoffs addressed to you that nobody has acknowledged.", {"agent": _S}, ("agent",), read_only=True),
    _tool("handoff_ack", "Mark a handoff as received.", {"handoff_id": {"type": "integer"}}, ("handoff_id",)),
    _tool("code_search", "Search the repository by exact words and by meaning. Returns the matching line ranges, not whole files.",
          {"query": _S, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, ("query",), read_only=True),
    _tool("fleet_status", "Health of every host, with the time it was last checked.", {}, read_only=True),
]


def _error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def handle(message, call_tool):
    """Returns the JSON-RPC reply, or None for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _error(None, -32600, "Invalid request")
    rid, method, params = message.get("id"), message["method"], message.get("params") or {}
    if "id" not in message:
        return None
    if method == "initialize":
        asked = params.get("protocolVersion")
        result = {"protocolVersion": asked if asked in VERSIONS else VERSIONS[0], "capabilities": {"tools": {}},
                  "serverInfo": {"name": "command-center", "version": "1.0.0"},
                  "instructions": "Call lease_acquire before editing files and lease_release when finished. Use code_search before reading whole files."}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        tool = next((t for t in TOOLS if t["name"] == params.get("name")), None)
        if tool is None:
            return _error(rid, -32602, f"Unknown tool {params.get('name')!r}")
        args = params.get("arguments") or {}
        schema = tool["inputSchema"]
        kinds = {"string": str, "integer": int, "array": list}
        bad = [k for k in schema["required"] if k not in args] + [
            k for k, v in args.items() if k not in schema["properties"] or not isinstance(v, kinds[schema["properties"][k]["type"]])]
        if bad:
            return _error(rid, -32602, f"Missing or invalid arguments: {', '.join(sorted(set(bad)))}")
        try:
            payload, failed = call_tool(tool["name"], args), False
        except (ValueError, LookupError, RuntimeError) as exc:
            payload, failed = {"error": str(exc)}, True
        result = {"content": [{"type": "text", "text": json.dumps(payload, default=str)}], "isError": failed}
    else:
        return _error(rid, -32601, f"Method not found: {method}")
    return {"jsonrpc": "2.0", "id": rid, "result": result}
