# tinymuse

A tiny personal AI agent in about 760 lines of Python. It is the companion code for the BlogLLM series
[How Muse works, and how to build one](https://blogllm.com/series/how-muse-works-and-how-to-build-one).

Each file is one idea from a real personal agent, kept small enough to read in one sitting:

| File | Idea |
| --- | --- |
| `agent.py` | The agent loop: model, tool calls, results, repeat until it answers |
| `context.py` | Context files (SOUL, USER, MEMORY, AGENTS) injected into every conversation |
| `memory.py` | Daily memory notes plus full-text search with citations |
| `tools.py`, `builtin.py` | Tool registry and the built-in tools, including `web_search` |
| `approvals.py` | Approval cards for risky actions like sending email |
| `vault.py` | Secrets the model only sees as handles (`vault:smtp`) |
| `fence.py` | Fencing outside content so pages cannot give the agent orders |
| `skills.py` | Skills as markdown playbooks the agent reads on demand |
| `connectors.py` | Talking to a tool server (MCP-style JSON-RPC) |
| `subagents.py` | Background sub-agents that hand results back |
| `scheduler.py` | Cron jobs that wake the agent later |
| `browser.py` | A Playwright browser tool (local) |
| `cloud_browser.py` | A real cloud browser for serverless hosts (Browserbase over CDP), with live view and take-over |
| `server.py`, `ui.html` | Web chat with live events, approvals and reactions |

This is an independent rebuild based on observing Muse from the inside in November 2026.
It is not Meta's code, and the real implementation may differ and change.

## Run it

```bash
pip install -r requirements.txt
pip install -r requirements-browser.txt && playwright install chromium   # only for the browse tool

./reset_home.sh                 # fresh copy of the example user's home

# Offline, no API key (deterministic fake model, good for tests)
MODEL=fake TINYMUSE_HOME=home python cli.py "remember that I like green tea" "recall green tea"
python tests/test_offline.py    # offline tests, no keys or network

# Any OpenAI-compatible endpoint
export LLM_BASE_URL=https://api.openai.com/v1 LLM_API_KEY=... LLM_MODEL=gpt-4o-mini
TINYMUSE_HOME=home uvicorn tinymuse.server:api --port 8765
# open http://127.0.0.1:8765
```

`CHROMIUM_PATH` can point the browse tool at a specific Chromium binary.

### Web search

`web_search` looks things up with [Tavily](https://tavily.com) and returns up to 5 short results with URLs,
clipped to about 2,000 characters. The agent is told to cite the URLs it used. It runs at most 2 searches
per message (`MAX_SEARCHES_PER_MESSAGE`). Set `TAVILY_API_KEY` to turn it on; without it the tool answers
"web search is off" and the agent says so. Results are fenced like web pages, so a page cannot give the agent orders.
### Cloud browser (serverless)

On a serverless host there is no Chromium, so `browse` and `browser_action` drive a real Chrome on
[Browserbase](https://www.browserbase.com) over one Chrome DevTools Protocol websocket (no Playwright needed).
Set `BROWSERBASE_API_KEY` and `BROWSERBASE_PROJECT_ID` to turn it on; without them `browse` only reads the
`/demo` pages and the UI says the live browser is off.

- `browse(url)` opens a page and returns its text (clipped to about 3,000 characters), the clickable texts
  and the form fields. `browser_action` then does `read`, `click`, `type`, `press_enter`, `scroll`, `back`,
  `screenshot` and `hand_over`.
- The chat shows a **Browser** card while the agent works (events stream as they happen). **Watch live**
  opens Browserbase's live view read-only; **Take control** lets the visitor drive it.
- The agent never types passwords, card numbers or codes: those fields are refused and the agent calls
  `hand_over`, which waits (up to `BROWSER_TAKEOVER_SECONDS`, 60) until the visitor taps Done or the sign-in
  form is gone. Sessions are created with recording and logging off.
- Local, private, link-local (169.254.169.254) and `file://` addresses are refused, also after redirects.
- Spending guards: one session per message, `BROWSER_SESSION_SECONDS` (120) per session, closed in a
  `finally` block when the turn ends, `BROWSER_PER_IP_PER_DAY` (3) and `BROWSER_GLOBAL_PER_DAY` (20) in
  instance memory (best effort), and `BROWSER_MONTHLY_CAP` (50 minutes) checked against Browserbase's own
  usage API. Over a cap, the agent falls back to `web_search` and says so.

The example home belongs to a made-up user, Maya Chen. All data in it is invented.

## Live demo

**https://tinymuse.vercel.app** runs on Vercel with a real model (Groq, `openai/gpt-oss-120b`) on a free
quota, capped at 10 messages an hour per visitor. Without a key it falls back to the offline fake model.
It works on phones and desktops, with a light and dark theme. Tap a suggestion on the welcome screen, or try
"remember that I like green tea", "what do I like to drink?", "where is my bike order?", "what skills do you have?"
or "what's the latest AI news today?" (searches the web and cites its sources).
Each reply shows the tools it used as a small expandable list.

Honest limits of the demo:

- The live demo uses a real model with its own tool choices. If its free quota is busy you get a short
  "try again in a minute" reply. Set `RATE_LIMIT_PER_HOUR` and `MAX_STEPS` to change the visitor caps.
- Memory lives in `/tmp` on the serverless instance. It is shared by every visitor and resets on a cold start.
  The browser keeps the facts your session saved and sends them back, so a recall still works if your
  next request lands on a fresh instance.
- The browser is the Browserbase cloud browser above when its keys are set (the made-up shop page at
  `/demo/order` is always read directly). There is no scheduler and no sub-agents (nothing runs after a request ends), and risky tools like `send_email`
  are denied because approval cards need the long-running server. The scheduler and sub-agent tools are
  left out of the model's tool list here.
- If the model rejects a request after a tool call (HTTP 400), tinymuse logs the provider's error and
  retries once without tools, so you still get an answer from the search results.
- Run it locally with `uvicorn` for the full set.

`app.py` is the Vercel entrypoint. It copies `example-home/` to `/tmp` and sets `MODEL=fake` and
`TINYMUSE_SERVERLESS=1`. To use a real model there, set `MODEL`, `LLM_BASE_URL`, `LLM_API_KEY` and
`LLM_MODEL` as environment variables in the Vercel project.

Every message writes one `tinymuse_msg` line to the function log (hashed IP, message length, tools used,
anything blocked; never the message text). The page sends Google Analytics events (message count and length,
tools used, browser sessions, watch live, take control, rate limits, model errors, suggestion and drawer taps),
again without message text. Tests: `python tests/test_offline.py` and `python tests/test_browser.py`.

## License

MIT
