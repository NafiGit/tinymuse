"""A toy tool server that speaks JSON-RPC 2.0 over stdio, in the style of MCP.

It is NOT a conformant MCP server (no handshake, no capabilities, no
protocol version). It only shows the shape: list tools, call a tool.
For real work use the official MCP SDKs.
"""
import json
import sys

EVENTS = [{"day": "2026-12-14", "title": "Lena's birthday dinner", "time": "19:00"},
          {"day": "2026-12-15", "title": "Bike service at Riverstone Bikes", "time": "10:30"}]

TOOLS = [{"name": "list_events", "description": "List calendar events on a day (YYYY-MM-DD).",
          "inputSchema": {"type": "object", "properties": {"day": {"type": "string"}}, "required": ["day"]}}]


def handle(req):
    if req["method"] == "tools/list":
        return {"tools": TOOLS}
    if req["method"] == "tools/call":
        args = req["params"]["arguments"]
        hits = [e for e in EVENTS if e["day"] == args["day"]]
        return {"content": [{"type": "text", "text": json.dumps(hits)}]}
    raise ValueError("unknown method")


for line in sys.stdin:
    req = json.loads(line)
    try:
        resp = {"jsonrpc": "2.0", "id": req["id"], "result": handle(req)}
    except Exception as e:
        resp = {"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32601, "message": str(e)}}
    print(json.dumps(resp), flush=True)
