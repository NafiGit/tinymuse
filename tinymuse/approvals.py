"""Approval cards. A risky tool call becomes a pending card; the loop waits
until the human taps Approve or Deny, or the card times out (= deny)."""
import threading
import uuid


class Approvals:
    def __init__(self):
        self.pending = {}  # id -> {"call", "event", "decision"}

    def request(self, call, timeout=300):
        aid = uuid.uuid4().hex[:8]
        item = {"id": aid, "call": call, "event": threading.Event(), "decision": None}
        self.pending[aid] = item
        return item

    def wait(self, item, timeout=300):
        item["event"].wait(timeout)
        self.pending.pop(item["id"], None)
        return item["decision"] or "timeout"

    def decide(self, aid, decision):
        item = self.pending.get(aid)
        if not item:
            return False
        item["decision"] = decision  # "approve" | "deny"
        item["event"].set()
        return True
