"""Web server: chat UI, streaming events (SSE), approvals, reactions."""
import asyncio
import json
import os
import threading
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse

from . import scheduler
from .agent import App

HOME = Path(os.environ.get("TINYMUSE_HOME", "home")).resolve()
app = App(HOME)
api = FastAPI()
UI = Path(__file__).parent / "ui.html"
DEMO = Path(__file__).parent / "demo"
reactions = {}


@api.on_event("startup")
def _start():
    scheduler.start(app)


@api.get("/", response_class=HTMLResponse)
def index():
    return UI.read_text()


@api.post("/api/send")
async def send(req: Request):
    body = await req.json()
    chat = app.chat(body.get("chat", "main"))
    threading.Thread(target=app.run_turn, args=(chat, body["text"]), daemon=True).start()
    return {"ok": True}


@api.get("/api/stream/{cid}")
async def stream(cid: str, after: int = -1):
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
