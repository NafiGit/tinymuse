"""The built-in tools."""
import json
import os
import threading
from datetime import datetime
from pathlib import Path

from .tools import tool

SERVERLESS = os.environ.get("TINYMUSE_SERVERLESS") == "1"
OFF = "{} is turned off in the serverless demo ({}). Run tinymuse locally to try it."
# Tools that cannot work on a serverless host. They are left out of the model's tool
# list there (offering a tool that only answers "off" wastes a step and can confuse
# strict APIs). browse stays, but only for the built-in /demo pages; see tool_schemas().
SERVERLESS_OFF = {"spawn_subagent", "schedule_job"}
DEMO_BROWSE = ("Read one of this demo's built-in pages (paths starting with /demo/, such as a shop's "
               "order page). Live web pages can't be opened here; use web_search for the web.")


LIVE_BROWSE = ("Open a public web page in a real cloud browser and read its text. The visitor can "
               "watch it live. One browser session per message, about 2 minutes, so open few pages. "
               "Also reads this demo's /demo/ pages.")


def live_browser():
    from .cloud_browser import configured
    return SERVERLESS and configured()


def disabled_tools():
    if not SERVERLESS:
        return {"browser_action"}  # the local build has its own Playwright browser
    return set(SERVERLESS_OFF) | (set() if live_browser() else {"browser_action"})


def tool_schemas(allowed=None):
    """The tool list the model sees: disabled tools removed, browse narrowed on serverless."""
    import copy
    from .tools import schemas
    off = disabled_tools()
    out = []
    for s in schemas(allowed):
        name = s["function"]["name"]
        if name in off:
            continue
        if SERVERLESS and name == "browse" and not live_browser():
            s = copy.deepcopy(s)
            s["function"]["description"] = DEMO_BROWSE
            s["function"]["parameters"]["properties"]["url"]["description"] = "a /demo/... path"
        elif SERVERLESS and name == "browse":
            s = copy.deepcopy(s)
            s["function"]["description"] = LIVE_BROWSE
        out.append(s)
    return out


@tool("Search the user's memory files. Returns lines with citations.", query="words to look for")
def memory_search(query, ctx):
    hits, ms = ctx["app"].memory.search(query)
    ctx["app"].stats.append({"memory_search_ms": ms, "hits": len(hits)})
    return json.dumps(hits) if hits else "no matches"


@tool("Save one durable fact about the user to memory.", fact="the fact, one sentence")
def memory_write(fact, ctx):
    return ctx["app"].memory.write(fact)


@tool("Send an email from the user's account.", risky=True,
      to="recipient address", subject="subject line", body="plain text body")
def send_email(to, subject, body, ctx):
    app = ctx["app"]
    password = app.vault.resolve("vault:smtp")  # resolved here, never shown to the model
    outbox = app.home / "outbox"
    outbox.mkdir(exist_ok=True)
    f = outbox / f"{datetime.now():%Y%m%d-%H%M%S}.eml"
    f.write_text(f"To: {to}\nSubject: {subject}\n\n{body}\n")
    # demo: a real build would call smtplib.SMTP_SSL(...).login(user, password)
    return f"queued to {to} (saved {f.name}, auth with {len(password)}-char secret)"


@tool("Show the user tappable reply options.", question="the question", options="options separated by |")
def ask_options(question, options, ctx):
    opts = [o.strip() for o in options.split("|") if o.strip()][:4]
    ctx["chat"].emit("options", question=question, options=opts)
    return "options shown; wait for the user's tap"


DEMO_PAGES = {"order", "account"}  # the made-up shop pages served by tinymuse itself


def _demo_page(url):
    """Read tinymuse's own demo shop pages without a browser, so the
    order-tracking skill also works on hosts without Chromium."""
    import html as _html
    import re
    m = re.match(r"^(?:https?://[^/]+)?/demo/(\w+)$", url.strip())
    if not m or m.group(1) not in DEMO_PAGES:
        return None
    raw = (Path(__file__).parent / "demo" / f"{m.group(1)}.html").read_text()
    title = re.search(r"<title>(.*?)</title>", raw, re.S)
    body = re.sub(r"(?s)<(style|script|head).*?</\1>", "", raw)
    body = re.sub(r"</td>\s*<td[^>]*>", " | ", body)
    text = _html.unescape(re.sub(r"<[^>]+>", "\n", body))
    text = "\n".join(l.strip() for l in text.splitlines() if l.strip())
    return f"Title: {title.group(1) if title else ''}\n\n{text}"


@tool("Open a web page in the agent's browser and read its text.", url="https://...")
def browse(url, ctx):
    local = _demo_page(url)
    if local is not None:
        return local
    if SERVERLESS:
        if not live_browser():
            return ("Live web pages can't be opened in this demo (the live browser is off). "
                    "Use web_search for web information, or answer from what you have.")
        from .cloud_browser import for_chat, url_problem
        bad = url_problem(url)
        if bad:
            return f"Refused: {bad}."
        b, problem = for_chat(ctx["chat"])
        if not b:
            return (f"The live browser is unavailable ({problem}). Use web_search instead, and tell the "
                    "visitor politely that the live browser is resting.")
        return b.open(url)
    try:
        from .browser import open_page
    except ImportError:
        return "The browser needs Playwright: pip install -r requirements-browser.txt && playwright install chromium"
    page = open_page(url, ctx["app"].home / "shots")
    ctx["chat"].emit("browser", url=url, title=page["title"], shot=page["shot"],
                     login=page["needs_login"])
    if page["needs_login"]:
        ctx["chat"].emit("takeover", url=url,
                         text="This page needs you to sign in. Open the live browser to take over.")
        return "The page asks for a sign-in. A takeover card was shown to the user; wait for them."
    return f"Title: {page['title']}\n\n{page['text']}"


@tool("Act in the cloud browser opened by browse, on the current page. Actions: read, click "
      "(target = visible text or CSS selector), type (target = field label, text = what to type), "
      "press_enter, scroll (target = up or down), back, screenshot (shows the visitor), hand_over "
      "(lets the visitor take control for sign-ins, payments or anything private; text = why). "
      "Never type passwords, card numbers or other private details.",
      action="read | click | type | press_enter | scroll | back | screenshot | hand_over",
      target="what to act on (optional)", text="text to type, or the reason for hand_over (optional)")
def browser_action(action, ctx, target="", text=""):
    from .cloud_browser import for_chat
    b, _ = for_chat(ctx["chat"], create=False)
    if not b:
        return "No browser is open in this message. Call browse with a URL first."
    return b.act(action, target, text)


@tool("Start a background sub-agent on a self-contained task. Its result comes back later.",
      task="everything the sub-agent needs to know")
def spawn_subagent(task, ctx):
    if SERVERLESS:
        return OFF.format("Sub-agents", "no background threads after a request ends")
    from .subagents import spawn
    sid = spawn(ctx["app"], ctx["chat"], task)
    return f"sub-agent {sid} started; its result will arrive as a handoff"


@tool("Schedule a job. cron is a 5-field cron expression in the user's timezone.",
      cron="e.g. '0 9 * * *'", task="what the job should do when it fires")
def schedule_job(cron, task, ctx):
    if SERVERLESS:
        return OFF.format("The scheduler", "nothing stays awake to fire jobs")
    from .scheduler import add_job
    job = add_job(ctx["app"], cron, task, ctx["chat"].id)
    return f"job {job['id']} scheduled; next run {job['next']}"


@tool("Find a skill (a markdown playbook) for a task.", query="the task")
def skill_search(query, ctx):
    from .skills import search
    return search(ctx["app"].home / "skills", query)


MAX_SEARCHES_PER_MESSAGE = int(os.environ.get("MAX_SEARCHES_PER_MESSAGE", "2"))
SEARCH_CHARS = 2000  # total size of what goes back to the model


def _searches_this_turn(chat):
    """web_search calls since the user's latest message (the current call included)."""
    n = 0
    for m in reversed(chat.messages):
        if m["role"] == "user":
            break
        for c in m.get("tool_calls") or []:
            if c["function"]["name"] == "web_search":
                n += 1
    return n


@tool("Search the web for current information (news, recent events, prices, anything after your "
      "training). Returns short snippets with URLs; cite the URLs you use.", query="what to search for")
def web_search(query, ctx):
    import httpx
    key = os.environ.get("TAVILY_API_KEY", "").strip()
    if not key:
        return ("Web search is off: no TAVILY_API_KEY is set on this server. "
                "Tell the user you can't look things up on the web here.")
    if _searches_this_turn(ctx["chat"]) > MAX_SEARCHES_PER_MESSAGE:
        return (f"Search limit reached ({MAX_SEARCHES_PER_MESSAGE} per message). "
                "Answer with what you already found.")
    query = " ".join(str(query).split())[:300]
    if not query:
        return "error: empty query"
    r = httpx.post("https://api.tavily.com/search", timeout=20,
                   headers={"Authorization": f"Bearer {key}"},
                   json={"query": query, "max_results": 5, "search_depth": "basic"})
    if r.status_code == 401:
        return "Web search failed: the search key was rejected (HTTP 401)."
    if r.status_code == 429:
        return "Web search is rate limited right now (HTTP 429). Answer without it."
    r.raise_for_status()
    results = r.json().get("results") or []
    if not results:
        return "no results"
    out, used = [], 0
    per = SEARCH_CHARS // len(results)
    for i, h in enumerate(results, 1):
        snippet = " ".join(str(h.get("content", "")).split())
        line = f"[{i}] {h.get('title', '').strip()}\n{h.get('url', '')}\n{snippet[:max(per - 120, 80)]}"
        if used + len(line) > SEARCH_CHARS:
            break
        out.append(line)
        used += len(line)
    return "\n\n".join(out) + "\n\nCite these as full URLs in a Sources list."
