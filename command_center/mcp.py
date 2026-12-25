"""Model Context Protocol endpoint (Streamable HTTP, stateless, JSON responses) so every agent shares the same board, locks and search."""
from __future__ import annotations

import json

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
_S = {"type": "string", "maxLength": 400}
_TEXT = {"type": "string", "minLength": 1, "maxLength": 4000}  # the same limit as a note written on the board


def _tool(name, description, props, required=(), read_only=False):
    return {"name": name, "description": description, "annotations": {"readOnlyHint": read_only},
            "inputSchema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}}


TOOLS = [
    _tool("task_list", "List tasks on the board. Lanes: needs_you, in_flight, review, backlog, shipped.",
          {"lane": _S, "owner": _S}, read_only=True),
    _tool("task_note", "Append a note to a task.", {"task_id": _S, "agent": {**_S, "maxLength": 64}, "note": _TEXT}, ("task_id", "agent", "note")),
    _tool("lease_acquire", "Lock files or directories before editing them. Fails and names the holder if another agent has an overlapping path. "
          "Paths are repo-relative; no globs. Release the lease when done.",
          {"agent": _S, "paths": {"type": "array", "items": _S, "minItems": 1, "maxItems": 200}, "repo": _S, "task": _S, "branch": _S,
           "ttl_seconds": {"type": "integer", "minimum": 30, "maximum": 28800}}, ("agent", "paths")),
    _tool("lease_renew", "Extend a lease you hold.", {"agent": _S, "lease_id": {"type": "integer"}, "ttl_seconds": {"type": "integer"}}, ("agent", "lease_id")),
    _tool("lease_release", "Release a lease you hold.", {"agent": _S, "lease_id": {"type": "integer"}}, ("agent", "lease_id")),
    _tool("lease_list", "Show active leases.", {"repo": _S}, read_only=True),
    _tool("handoff_post", "Hand work to another agent or a person.", {"from_agent": _S, "to_agent": _S, "message": {**_TEXT, "maxLength": 8000}, "task": _S},
          ("from_agent", "to_agent", "message")),
    _tool("handoff_inbox", "Read handoffs addressed to you that nobody has acknowledged.", {"agent": _S}, ("agent",), read_only=True),
    _tool("handoff_ack", "Mark a handoff as received.", {"handoff_id": {"type": "integer"}}, ("handoff_id",)),
    _tool("code_search", "Search the repository by exact words and by meaning. Returns the matching line ranges, not whole files.",
          {"query": _S, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, ("query",), read_only=True),
    _tool("fleet_status", "Health of every host, with the time it was last checked.", {}, read_only=True),
]


def _fits(value, schema):
    """The parts of JSON Schema used above: type, length and number of items."""
    kind = {"string": str, "integer": int, "array": list}[schema["type"]]
    if not isinstance(value, kind) or isinstance(value, bool):
        return False
    if kind is int:
        return True  # the store checks ranges and says what is allowed
    low, high = ("minLength", "maxLength") if kind is str else ("minItems", "maxItems")
    return schema.get(low, 0) <= len(value) <= schema[high] and (kind is str or all(_fits(v, schema["items"]) for v in value))


def _error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def handle(message, call_tool):
    """Returns the JSON-RPC reply, or None for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _error(None, -32600, "Invalid request")
    rid, method, params = message.get("id"), message["method"], message.get("params")
    if "id" not in message:
        return None
    params = {} if params is None else params
    if not isinstance(params, dict):
        return _error(rid, -32602, "params must be an object")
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
        args = params.get("arguments")
        args = {} if args is None else args
        if not isinstance(args, dict):
            return _error(rid, -32602, "arguments must be an object")
        schema = tool["inputSchema"]
        bad = [k for k in schema["required"] if k not in args] + [
            k for k, v in args.items() if k not in schema["properties"] or not _fits(v, schema["properties"][k])]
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
