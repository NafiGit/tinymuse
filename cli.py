"""Run the agent loop from the terminal. Approvals are auto-answered by
APPROVE=yes|no so the script can run unattended in tests."""
import os
import sys
import threading
import time
from pathlib import Path

from tinymuse.agent import App

home = Path(os.environ.get("TINYMUSE_HOME", "home"))
app = App(home)
chat = app.chat("cli")


def auto_approve():
    while True:
        for aid in list(app.approvals.pending):
            app.approvals.decide(aid, "approve" if os.environ.get("APPROVE") == "yes" else "deny")
        time.sleep(0.2)


threading.Thread(target=auto_approve, daemon=True).start()
for text in sys.argv[1:]:
    print(f"\n> {text}")
    start = len(chat.events)
    turn = app.run_turn(chat, text)
    for e in chat.events[start:]:
        if e["type"] in ("tool_call", "approval", "approval_done", "tool_result"):
            print(f"  [{e['type']}] {e.get('name', '')} {str(e.get('args', e.get('decision', e.get('text', ''))))[:140]}")
    print(chat.messages[-1]["content"])
    print(f"  steps={turn['steps']} tokens={turn['tokens']} model_s={turn['model_s']:.1f}")
