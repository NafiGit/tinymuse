"""Web server: chat UI, streaming events (SSE), approvals, reactions."""
import asyncio
import json
import os
import re
import threading
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse

from . import scheduler
from .agent import App

HOME = Path(os.environ.get("TINYMUSE_HOME", "home")).resolve()
app = App(HOME)
api = FastAPI()
UI = Path(__file__).parent / "ui.html"
DEMO = Path(__file__).parent / "demo"
reactions = {}
# On a serverless host (Vercel) there are no long-lived threads or open streams,
# so a turn runs inside the request and its events come back in the response.
SERVERLESS = os.environ.get("TINYMUSE_SERVERLESS") == "1"
MAX_CHATS = 300
# Visitors spend the owner's model quota, so cap messages per IP (best effort:
# counters live in this instance's memory and reset on a cold start).
RATE_PER_HOUR = int(os.environ.get("RATE_LIMIT_PER_HOUR", "10"))
_hits = {}


def _ip(req):
    return (req.headers.get("x-forwarded-for") or (req.client.host if req.client else "?")).split(",")[0].strip()


def _log(ip, text, turn=None, blocked=None):
    """One line per message for the Vercel logs: no message text, only what happened."""
    from .cloud_browser import ip_hash
    t = turn or {}
    print("tinymuse_msg " + json.dumps({"ip": ip_hash(ip), "len": len(text), "tools": t.get("tools", []),
                                        "steps": t.get("steps"), "error": t.get("error"),
                                        "blocked": blocked, "secs": round(t.get("total_s", 0), 1)}),
          flush=True)


def _rate_ok(req):
    import time
    ip = _ip(req)
    now = time.time()
    recent = [t for t in _hits.get(ip, []) if now - t < 3600]
    if len(recent) >= RATE_PER_HOUR:
        _hits[ip] = recent
        return False
    recent.append(now)
    _hits[ip] = recent
    if len(_hits) > 5000:
        _hits.clear()
    return True


def _session_chat(body):
    """Serverless: one chat per browser session, so visitors don't share a transcript."""
    sid = re.sub(r"[^a-zA-Z0-9]", "", str(body.get("session", "")))[:24]
    cid = f"s-{sid}" if sid else body.get("chat", "main")
    if cid not in app.chats and len(app.chats) >= MAX_CHATS:
        app.chats.pop(next(iter(app.chats)))
    return app.chat(cid)


def _restore_facts(facts):
    """Serverless instances come and go. The browser keeps the facts this session saved
    and sends them back, so a fact saved on one instance can be recalled on another."""
    if not isinstance(facts, list):
        return
    known = "\n".join(f.read_text() for f in app.memory.files())
    for fact in facts[-20:]:
        fact = " ".join(str(fact).split())[:200]
        if fact and fact not in known:
            app.memory.write(fact)
            known += "\n" + fact


@api.on_event("startup")
def _start():
    if not SERVERLESS:
        scheduler.start(app)


@api.get("/", response_class=HTMLResponse)
def index():
    flag = "true" if SERVERLESS else "false"
    real = "false" if os.environ.get("MODEL", "openai") == "fake" else "true"
    label = json.dumps(os.environ.get("LLM_MODEL", "") if real == "true" else "")
    from .builtin import live_browser
    browser = "true" if live_browser() else "false"
    return UI.read_text().replace("/*TM_CONFIG*/",
                                  f"window.TM_SERVERLESS={flag};window.TM_REAL={real};window.TM_MODEL={label};"
                                  f"window.TM_BROWSER={browser};", 1)


@api.post("/api/send")
async def send(req: Request):
    body = await req.json()
    text = str(body.get("text", ""))[:500]
    if SERVERLESS:
        chat = _session_chat(body)
        if os.environ.get("MODEL", "openai") != "fake" and not _rate_ok(req):
            start = len(chat.events)
            chat.emit("message", role="user", text=text)
            chat.emit("message", role="assistant",
                      text=f"This demo allows {RATE_PER_HOUR} messages an hour per visitor, so the free "
                           "model quota lasts for everyone. Please try again later.")
            _log(_ip(req), text, blocked="message_rate")
            return {"ok": True, "events": chat.events[start:], "saved_facts": [], "rate_limited": True}
        _restore_facts(body.get("facts"))
        chat.client_ip = _ip(req)
        chat.blocked_reason = None
        start = len(chat.events)
        if body.get("stream"):
            return StreamingResponse(_stream_turn(chat, text, start), media_type="application/x-ndjson",
                                     headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        turn = await run_in_threadpool(app.run_turn, chat, text)
        _log(chat.client_ip, text, turn, chat.blocked_reason)
        events = chat.events[start:]
        saved = [e["args"].get("fact") for e in events
                 if e["type"] == "tool_call" and e["name"] == "memory_write"]
        return {"ok": True, "events": events, "saved_facts": [f for f in saved if f]}
    chat = app.chat(body.get("chat", "main"))
    threading.Thread(target=app.run_turn, args=(chat, text), daemon=True).start()
    return {"ok": True}


def _saved(events):
    saved = [e["args"].get("fact") for e in events if e["type"] == "tool_call" and e["name"] == "memory_write"]
    return [f for f in saved if f]


def _stream_turn(chat, text, start):
    """Run the turn in a thread and stream its events as they happen (one JSON per line),
    so the Browser card and its live view show up while the agent is still working."""
    box = {}

    def work():
        try:
            box["turn"] = app.run_turn(chat, text)
        except Exception as e:  # noqa: BLE001
            box["err"] = type(e).__name__
        finally:
            with chat.cond:
                box["done"] = True
                chat.cond.notify_all()

    threading.Thread(target=work, daemon=True).start()
    sent = start
    while True:
        with chat.cond:
            while len(chat.events) <= sent and not box.get("done"):
                chat.cond.wait(timeout=10)
            new, finished = chat.events[sent:], box.get("done")
        for e in new:
            yield json.dumps(e) + "\n"
        sent += len(new)
        if finished and sent >= len(chat.events):
            break
    _log(chat.client_ip, text, box.get("turn"), chat.blocked_reason or box.get("err"))
    yield json.dumps({"type": "done", "saved_facts": _saved(chat.events[start:])}) + "\n"


@api.post("/api/browser/done")
async def browser_done(req: Request):
    """The visitor finished a hand-over. Only reaches the waiting turn when the same server
    instance handles it; otherwise the turn notices the page moved on, or times out."""
    from .cloud_browser import DONE
    b = await req.json()
    sid = re.sub(r"[^a-f0-9-]", "", str(b.get("session", "")))[:40]
    if sid:
        DONE[sid] = True
    return {"ok": True}


@api.get("/api/stream/{cid}")
async def stream(cid: str, after: int = -1):
    if SERVERLESS:
        return Response(status_code=204)  # 204 tells EventSource not to reconnect
    chat = app.chat(cid)

    async def gen():
        seen = after
        while True:
            new = [e for e in chat.events if e["seq"] > seen]
            for e in new:
                seen = e["seq"]
                yield f"data: {json.dumps(e)}\n\n"
            await asyncio.sleep(0.25)
    return StreamingResponse(gen(), media_type="text/event-stream")


@api.post("/api/approve")
async def approve(req: Request):
    b = await req.json()
    return {"ok": app.approvals.decide(b["id"], b["decision"])}


@api.post("/api/react")
async def react(req: Request):
    b = await req.json()
    reactions[(b["chat"], b["seq"])] = b["emoji"]
    return {"ok": True}


@api.get("/api/memory")
def memory():
    files = app.memory.files()
    return {str(f.relative_to(HOME)): f.read_text() for f in files[-3:]}


@api.get("/api/jobs")
def jobs():
    return scheduler.load(app)


@api.get("/shots/{name}")
def shot(name: str):
    return FileResponse(HOME / "shots" / Path(name).name)


@api.get("/demo/{page}", response_class=HTMLResponse)
def demo(page: str):
    return (DEMO / f"{Path(page).name}.html").read_text()


@api.get("/api/stats")
def stats():
    return app.stats
