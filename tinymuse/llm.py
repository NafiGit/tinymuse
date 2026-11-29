"""Model client. Any OpenAI-compatible chat endpoint works.

Set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL, or use MODEL=fake for a
deterministic offline model (good for tests).
"""
import json
import os
import time

import httpx


class Reply:
    def __init__(self, text, tool_calls, usage, seconds):
        self.text = text or ""
        self.tool_calls = tool_calls or []  # [{"id","name","args"}]
        self.usage = usage or {}
        self.seconds = seconds


def _parse(choice_msg, usage, seconds):
    calls = []
    for c in choice_msg.get("tool_calls") or []:
        args = c["function"].get("arguments") or "{}"
        calls.append({"id": c.get("id", "call"), "name": c["function"]["name"],
                      "args": json.loads(args) if isinstance(args, str) else args})
    return Reply(choice_msg.get("content"), calls, usage, seconds)


class OpenAICompatible:
    def __init__(self):
        self.base = os.environ["LLM_BASE_URL"].rstrip("/")
        self.key = os.environ["LLM_API_KEY"]
        self.model = os.environ.get("LLM_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast")

    def chat(self, messages, tools=None):
        t0 = time.perf_counter()
        body = {"model": self.model, "messages": messages}
        if tools:
            body["tools"] = tools
        r = httpx.post(f"{self.base}/chat/completions", json=body, timeout=120,
                       headers={"Authorization": f"Bearer {self.key}"})
        r.raise_for_status()
        d = r.json()
        return _parse(d["choices"][0]["message"], d.get("usage"), time.perf_counter() - t0)


class FakeModel:
    """Deterministic offline model for tests. It picks a tool by keyword and
    fills the arguments with simple rules, so the loop can run without a key."""
    import re as _re

    def _args(self, tool, text):
        if tool == "memory_write":
            return {"fact": text.split("that", 1)[-1].strip(" .")}
        if tool == "memory_search":
            return {"query": text}
        if tool == "send_email":
            to = self._re.search(r"[\w.+-]+@[\w.-]+", text)
            return {"to": to.group(0) if to else "", "subject": "Quick note",
                    "body": text.split("that", 1)[-1].strip(" .")}
        if tool == "browse":
            url = self._re.search(r"https?://\S+", text)
            return {"url": url.group(0) if url else ""}
        if tool == "schedule_job":
            return {"cron": "0 9 * * *", "task": text}
        return {}

    RULES = [("remember", "memory_write"), ("recall", "memory_search"),
             ("email", "send_email"), ("http", "browse"), ("every day", "schedule_job")]

    def chat(self, messages, tools=None):
        last = messages[-1]
        if last["role"] == "tool":
            return Reply("Done: " + last["content"][:160], [], {"total_tokens": 0}, 0.0)
        names = {t["function"]["name"] for t in tools or []}
        for word, tool in self.RULES:
            if word in last["content"].lower() and tool in names:
                return Reply("", [{"id": "fake1", "name": tool,
                                   "args": self._args(tool, last["content"])}], {"total_tokens": 0}, 0.0)
        return Reply("You said: " + last["content"], [], {"total_tokens": 0}, 0.0)


def get_model():
    kind = os.environ.get("MODEL", "openai")
    if kind == "fake":
        return FakeModel()
    return OpenAICompatible()
