"""Sub-agents: a fresh transcript, a narrower tool list, a background thread.
When it finishes, its final answer is handed back to the parent chat as a
new turn, so the parent can fold it into a reply."""
import threading

CHILD_TOOLS = {"memory_search", "browse", "skill_search"}  # no sending, no spawning


def spawn(app, parent, task):
    sid = app.new_id()
    child = app.chat(f"sub-{sid}", f"Sub-agent {sid}")
    parent.emit("subagent", id=sid, task=task[:200], status="running")

    def work():
        try:
            app.run_turn(child, "You are a sub-agent. Do this task with your tools, then reply with a short plain-text result.\n\nTask: " + task,
                         allowed_tools=CHILD_TOOLS)
            result = child.messages[-1]["content"]
            status = "done"
        except Exception as e:
            result, status = f"failed: {e}", "failed"
        parent.emit("subagent", id=sid, status=status)
        app.run_turn(parent, f"[Handoff from sub-agent {sid}, status {status}]\n{result}", role="handoff")

    threading.Thread(target=work, daemon=True).start()
    return sid
