"""Connect a stdio tool server and register its tools in the agent's registry."""
import itertools
import json
import subprocess
import sys

from .tools import REGISTRY


class StdioServer:
    def __init__(self, cmd):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.ids = itertools.count(1)

    def rpc(self, method, params=None):
        req = {"jsonrpc": "2.0", "id": next(self.ids), "method": method, "params": params or {}}
        self.p.stdin.write(json.dumps(req) + "\n")
        self.p.stdin.flush()
        resp = json.loads(self.p.stdout.readline())
        if "error" in resp:
            raise RuntimeError(resp["error"]["message"])
        return resp["result"]


def connect(name, cmd):
    """Every remote tool becomes a local tool named <server>__<tool>."""
    server = StdioServer(cmd)
    for t in server.rpc("tools/list")["tools"]:
        def call(ctx, _t=t["name"], **args):
            out = server.rpc("tools/call", {"name": _t, "arguments": args})
            return "\n".join(c["text"] for c in out["content"] if c["type"] == "text")
        REGISTRY[f"{name}__{t['name']}"] = {
            "fn": call, "risky": False,
            "schema": {"type": "function", "function": {
                "name": f"{name}__{t['name']}", "description": t["description"],
                "parameters": t["inputSchema"]}}}
    return server


if __name__ == "__main__":
    connect("calendar", [sys.executable, "tool_server/calendar_server.py"])
    print("registered:", [n for n in REGISTRY if "__" in n])
    print(REGISTRY["calendar__list_events"]["fn"](ctx={}, day="2026-12-14"))
