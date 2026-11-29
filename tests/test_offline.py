"""Offline tests: python tests/test_offline.py (no API keys, no network)."""
import os, sys, json, shutil, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["MODEL"]="fake"; os.environ["TINYMUSE_SERVERLESS"]="1"
home=Path(tempfile.mkdtemp())/"home"; shutil.copytree(Path(__file__).resolve().parents[1] / "example-home", home)
import httpx
calls=[]
class R:
    def __init__(s,code,data): s.status_code=code; s._d=data
    def json(s): return s._d
    def raise_for_status(s):
        if s.status_code>=400: raise httpx.HTTPStatusError("x",request=None,response=s)
def fake_post(url, **kw):
    calls.append((url, kw["json"], "Authorization" in kw["headers"]))
    assert url=="https://api.tavily.com/search"
    return R(200,{"results":[{"title":f"Story {i}","url":f"https://example.com/{i}","content":"word "*500} for i in range(5)]})
from tinymuse.agent import App
from tinymuse import builtin
app=App(home); ok=0
def run(text, cid):
    c=app.chat(cid); n=len(c.events); app.run_turn(c,text); return c, c.events[n:]
def reply(ev): return [e["text"] for e in ev if e["type"]=="message" and e["role"]=="assistant"][-1]
# 1 no key
os.environ.pop("TAVILY_API_KEY",None)
c,ev=run("what's the latest AI news today?","a"); r=reply(ev)
assert "Web search is off" in r, r; print("PASS no-key ->", r); ok+=1
# 2 with key, mocked
os.environ["TAVILY_API_KEY"]="test-not-real"
real=httpx.post; httpx.post=fake_post
c,ev=run("search the latest AI news","b"); r=reply(ev)
assert calls and calls[-1][1]["query"]=="the latest AI news" and calls[-1][1]["max_results"]==5 and calls[-1][2], calls
assert "https://example.com/1" in r and "Sources" in r, r
tr=[m for m in c.messages if m["role"]=="tool"][-1]["content"]
assert tr.startswith("<untrusted") and len(tr)<2300, len(tr)
print("PASS search ->", r.splitlines()[0], "| tool result chars", len(tr)); ok+=1
# 3 cap: simulate 3 calls in one turn
chat=app.chat("cap"); chat.add({"role":"user","content":"x"})
outs=[]
for i in range(3):
    chat.add({"role":"assistant","content":"","tool_calls":[{"id":f"c{i}","type":"function","function":{"name":"web_search","arguments":"{}"}}]})
    outs.append(app.run_tool(chat,{"id":f"c{i}","name":"web_search","args":{"query":"q"}}))
    chat.add({"role":"tool","tool_call_id":f"c{i}","content":outs[-1]})
assert "example.com" in outs[0] and "example.com" in outs[1] and "Search limit reached" in outs[2], outs[2]
print("PASS cap: 3rd search refused"); ok+=1
# 4 schema exposed to real model
names={s["function"]["name"] for s in builtin.tool_schemas()}
assert "web_search" in names; print("PASS schema listed"); ok+=1
# 4b disabled tools are hidden from the tool list on serverless, shown when running locally
assert not names & {"spawn_subagent","schedule_job"}, names
br=[s for s in builtin.tool_schemas() if s["function"]["name"]=="browse"][0]
assert "/demo/" in br["function"]["description"], br
builtin.SERVERLESS=False
local={s["function"]["name"] for s in builtin.tool_schemas()}
assert {"spawn_subagent","schedule_job","browse"} <= local, local
builtin.SERVERLESS=True
print("PASS disabled tools hidden on serverless, shown locally"); ok+=1
# 4c a 400 after a tool round is retried once without tools
class R400(Exception):
    def __init__(s): s.response=type("Resp",(),{"status_code":400})()
from tinymuse.llm import Reply
class Scripted:
    def __init__(s): s.calls=[]
    def chat(s, messages, tools=None):
        s.calls.append(tools is not None)
        if len(s.calls)==1: return Reply("",[{"id":"t1","name":"web_search","args":{"query":"f1"}}],{},0)
        if tools: raise R400()
        assert not any(m["role"]=="tool" or m.get("tool_calls") for m in messages), messages
        return Reply("Answer.\n\nSources:\nhttps://example.com/0",[],{},0)
saved=app.model; app.model=Scripted(); httpx.post=fake_post
c,ev=run("who won the latest race?","retry"); r=reply(ev)
assert app.model.calls==[True,True,False] and "https://example.com/0" in r, (app.model.calls,r)
app.model=saved
print("PASS 400 after tools retried once without tools"); ok+=1
httpx.post=real
# 5 existing flows unaffected
for text, want in [("remember that I like green tea","Got it"),("what do I like to drink?","green tea"),("where is my bike order?","RB-20417"),("what skills do you have?","order-tracking"),("hi","tinymuse"),("email lena@example.com that I'm running late","approval")]:
    c,ev=run(text,"z"+str(abs(hash(text)))); r=reply(ev); assert want.lower() in r.lower(), (text,r); ok+=1
    tools=[e["name"] for e in ev if e["type"]=="tool_call"]; assert "web_search" not in tools,(text,tools)
print("PASS existing flows (6)"); print("ALL", ok, "passed")
