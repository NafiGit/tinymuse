"""Model client. Any OpenAI-compatible chat endpoint works.

Set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL, or use MODEL=fake for a
deterministic offline model (good for tests).
"""
import json
import os
import sys
import time

import httpx


def _log_error(r):
    """Log the provider's error (status, type, code, message) so a failure is diagnosable.
    Never the key; the message is capped at 200 characters because it can echo user text."""
    try:
        err = r.json().get("error") or {}
        if not isinstance(err, dict):
            err = {"message": str(err)}
    except ValueError:
        err = {"message": r.text}
    msg = " ".join(str(err.get("message", "")).split())[:200]
    print(f"tinymuse: model HTTP {r.status_code} type={err.get('type')} code={err.get('code')} "
          f"message={msg!r}", file=sys.stderr, flush=True)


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
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        calls.append({"id": c.get("id", "call"), "name": c["function"]["name"],
                      "args": args if isinstance(args, dict) else {}})
    return Reply(choice_msg.get("content"), calls, usage, seconds)


class OpenAICompatible:
    def __init__(self):
        self.base = os.environ["LLM_BASE_URL"].rstrip("/")
        self.key = os.environ["LLM_API_KEY"]
        self.model = os.environ.get("LLM_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast")

    def chat(self, messages, tools=None):
        t0 = time.perf_counter()
        body = {"model": self.model, "messages": messages,
                "max_tokens": int(os.environ.get("LLM_MAX_TOKENS", "2048"))}
        if tools:
            body["tools"] = tools
        r = httpx.post(f"{self.base}/chat/completions", json=body, timeout=120,
                       headers={"Authorization": f"Bearer {self.key}"})
        if r.status_code >= 400:
            _log_error(r)
        r.raise_for_status()
        d = r.json()
        return _parse(d["choices"][0]["message"], d.get("usage"), time.perf_counter() - t0)


class FakeModel:
    """Deterministic offline model for tests and the public demo.

    It does not think. It matches common phrasings to an intent, calls the
    right tool, and writes a short reply from the tool results, so the whole
    loop (tools, memory, skills, approvals) runs without an API key."""
    import re as _re

    STOP = set("a an the i me my you your is are was do does did what whats what's who about "
               "know tell to of for and or please can could would that this it on in at with "
               "remember recall note save keep mind search find anything".split())

    def _words(self, text):
        return [w for w in self._re.findall(r"[a-z0-9-]+", text.lower()) if w not in self.STOP and len(w) > 2]

    def intent(self, text):
        t = text.lower().strip()
        r = self._re
        if r.search(r"@|\b(e-?mail|mail)\b", t):
            return "email"
        if r.search(r"\b(every (day|morning|evening|week|monday|night)|remind me|daily|schedule)\b", t):
            return "schedule"
        if r.search(r"\b(order|bike|rb-?20417|deliver|delivery|riverstone|parcel|package|track)\b", t):
            return "order"
        if r.search(r"\b(skills?|playbooks?|what can you do|capabilit)", t):
            return "skills"
        if r.search(r"https?://", t):
            return "browse"
        if r.search(r"^(remember|note|save|don't forget|dont forget|keep in mind)\b|\bremember (that|this)\b|^(i (like|love|prefer|hate|am|live|work)|my (name|favou?rite|birthday)\b)", t):
            return "remember"
        if (r.search(r"\b(latest|news|today|tonight|this (week|month|year)|current(ly)?|right now|search( the web| online| for)?|look up|google|who won|score|price of|weather|released?|announced?)\b", t)
                and not r.search(r"\b(memory|about me|my |remember)", t)):
            return "search"
        if r.search(r"\b(recall|what do you know|do you remember|what did i|what('s| is) my|who is|who's|what do i|about me|tell me about)\b", t) or t.endswith("?") and r.search(r"\b(i|my|me|lena|maya|sister)\b", t):
            return "recall"
        if r.search(r"^(hi|hey|hello|yo|hola|namaste|good (morning|evening|afternoon))\b", t):
            return "hello"
        return "unknown"

    def _fact(self, text):
        t = text.strip().rstrip(".!")
        m = self._re.match(r"(?i)^(please )?(remember|note|save|don't forget|dont forget|keep in mind)( that| this)?[:,]?\s*", t)
        if m:
            t = t[m.end():]
        t = self._re.sub(r"(?i)^i am\b|^i'm\b", "User is", t)
        t = self._re.sub(r"(?i)^i (like|love|prefer|hate|live|work|want|need|drink|eat)\b",
                         lambda m: "User " + m.group(1).lower() + "s", t)
        t = self._re.sub(r"(?i)^i\b", "User", t)
        t = self._re.sub(r"(?i)^my\b", "User's", t)
        return t[:200] or text

    def _query(self, text):
        words = self._words(text)
        if not words or self._re.search(r"(?i)about me|know about", text):
            return "Maya User likes prefers sister order"
        # simple synonyms so "drink" finds "tea" and so on
        extra = {"drink": "tea coffee", "drinks": "tea coffee", "sister": "Lena", "visit": "visits Saturdays",
                 "weekend": "Saturdays", "name": "Name Maya"}
        return " ".join(words + [extra[w] for w in words if w in extra])

    def _call(self, name, args):
        return Reply("", [{"id": f"fake-{name}", "name": name, "args": args}], {"total_tokens": 0}, 0.0)

    def _say(self, text):
        return Reply(text, [], {"total_tokens": 0}, 0.0)

    HELP = ("I'm running on a tiny offline stand-in model, so I understand a few kinds of request. Try:\n"
            "- \"remember that I like green tea\"\n- \"what do you know about me?\"\n"
            "- \"where is my bike order?\"\n- \"what skills do you have?\"\n"
            "- \"search the latest AI news\" (needs a search key on the server)\n"
            "- \"email lena@example.com that I'm running late\" (shows the approval rule)")

    def chat(self, messages, tools=None):
        # the user's message for this turn, and the tool results gathered so far
        idx = max(i for i, m in enumerate(messages) if m["role"] == "user")
        text = messages[idx]["content"]
        results = {}
        for m in messages[idx + 1:]:
            if m["role"] == "tool":
                name = m["tool_call_id"].replace("fake-", "")
                results[name] = m["content"]
        names = {t["function"]["name"] for t in tools or []}
        kind = self.intent(text)

        if kind == "hello":
            return self._say("Hi! I'm tinymuse, a small personal agent. I keep memory in markdown files, follow "
                             "skills, and ask before anything risky. Tap a suggestion or ask what I know about you.")
        if kind == "remember" and "memory_write" in names:
            if "memory_write" not in results:
                return self._call("memory_write", {"fact": self._fact(text)})
            where = results["memory_write"].replace("already saved in ", "").replace("saved to ", "")
            return self._say(f"Got it, I'll remember that. Saved to `{where}`.")
        if kind == "recall" and "memory_search" in names:
            if "memory_search" not in results:
                return self._call("memory_search", {"query": self._query(text)})
            return self._say(self._recall_reply(results["memory_search"]))
        if kind == "skills" and "skill_search" in names:
            if "skill_search" not in results:
                return self._call("skill_search", {"query": "track order draft email"})
            return self._say("My skills are markdown playbooks in skills/. I have two right now:\n"
                             "- order-tracking: find the order, open the shop page, report status and delivery window\n"
                             "- email-drafting: draft in your voice, then send only after you approve\n\n"
                             "Try \"where is my bike order?\" to watch one run.")
        if kind == "order":
            if "skill_search" in names and "skill_search" not in results:
                return self._call("skill_search", {"query": "track order"})
            if "memory_search" in names and "memory_search" not in results:
                return self._call("memory_search", {"query": "Riverstone order RB-20417 page"})
            if "browse" in names and "browse" not in results:
                return self._call("browse", {"url": "/demo/order"})
            page = results.get("browse", "")
            status = self._re.search(r"Status\s*\|?\s*([^\n|]+)", page)
            when = self._re.search(r"Expected\s*\|?\s*([^\n|]+)", page)
            if status and when:
                return self._say(f"Your Riverstone order RB-20417 (commuter bike, size M) is "
                                 f"{status.group(1).strip().lower()}, expected {when.group(1).strip()[0].lower() + when.group(1).strip()[1:]}.\n\n"
                                 "I followed the order-tracking skill: found the order number in memory, "
                                 "then read the shop's order page.")
            return self._say("I found your order RB-20417 in memory but could not read the order page.")
        if kind == "email" and "send_email" in names:
            if "send_email" not in results:
                to = self._re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
                body = self._re.split(r"(?i)\bthat\b|:", text, 1)[-1].strip(" .")
                return self._call("send_email", {"to": to.group(0) if to else "lena@example.com",
                                                 "subject": "Quick note", "body": body})
            if "denies risky" in results["send_email"]:
                return self._say("Sending email is a risky action, so tinymuse never does it without your OK on an "
                                 "approval card. This public demo can't show cards, so the send was blocked. "
                                 "Run tinymuse locally to approve or deny it yourself.")
            return self._say(results["send_email"])
        if kind == "schedule" and "schedule_job" in names:
            if "schedule_job" not in results:
                return self._call("schedule_job", {"cron": "0 9 * * *", "task": text})
            return self._say(results["schedule_job"])
        if kind == "schedule":
            return self._say("Scheduling is turned off in this serverless demo (nothing stays awake to fire "
                             "jobs). Run tinymuse locally to try it.")
        if kind == "search" and "web_search" in names:
            if "web_search" not in results:
                q = self._re.sub(r"(?i)^(please )?(search( the web| online)?( for)?|look up|google)\s*", "", text).strip(" ?.!")
                return self._call("web_search", {"query": q or text})
            return self._say(self._search_reply(results["web_search"]))
        if kind == "browse" and "browse" in names:
            if "browse" not in results:
                url = self._re.search(r"https?://\S+", text)
                return self._call("browse", {"url": url.group(0)})
            return self._say(results["browse"][:400])
        return self._say("I'm not sure what you mean. " + self.HELP)

    def _search_reply(self, raw):
        body = self._re.sub(r"</?untrusted[^>]*>", "", raw).strip()
        if body.startswith(("Web search is off", "Web search failed", "Web search is rate", "Search limit", "error")):
            return body.split(" Tell the user")[0]
        if body == "no results":
            return "The web search came back empty. Try different words."
        hits = self._re.findall(r"\[(\d+)\] ([^\n]*)\n(https?://\S+)", body)
        if not hits:
            return body[:400]
        lines = [f"- {title.strip() or url}  [{n}]" for n, title, url in hits[:3]]
        srcs = [f"[{n}] {url}" for n, _, url in hits[:3]]
        return ("Here's what the web says (I'm the offline stand-in model, so I only list the top results):\n"
                + "\n".join(lines) + "\n\nSources:\n" + "\n".join(srcs))

    def _recall_reply(self, raw):
        if raw.strip() == "no matches":
            return "I couldn't find anything about that in memory. Tell me with \"remember that ...\" and I'll save it."
        import json as _json
        try:
            hits = _json.loads(raw)
        except ValueError:
            return raw[:400]
        lines, seen = [], set()
        for h in hits[:5]:
            txt = self._re.sub(r"^[-#\s]*(\[fact\]\s*)?", "", h["text"]).strip()
            if txt and txt not in seen:
                seen.add(txt)
                lines.append(f"- {txt}  [{h['cite']}]")
        return "Here's what I have in memory:\n" + "\n".join(lines) if lines else "Nothing useful in memory yet."


def get_model():
    kind = os.environ.get("MODEL", "openai")
    if kind == "fake":
        return FakeModel()
    return OpenAICompatible()
