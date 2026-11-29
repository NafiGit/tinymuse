"""A real cloud browser for the serverless demo (Browserbase + the Chrome DevTools Protocol).

Why not Playwright here: a serverless function has no Chromium, so the browser runs on
Browserbase and we drive it over one CDP websocket. The few commands we need (navigate,
evaluate, type, screenshot) are small enough to speak directly, which keeps the function tiny.

One session per message: the first browser call in a turn opens it, the agent loop closes
it when the turn ends (always, in a finally block). Visitors can watch the session live and
take control through Browserbase's live view URL, shown in the chat as a Browser card.

Spending guards (the owner's free plan has 60 browser minutes a month):
  * session timeout BROWSER_SESSION_SECONDS (default 120), checked again before every action
  * BROWSER_PER_IP_PER_DAY (3) and BROWSER_GLOBAL_PER_DAY (20), best effort (instance memory)
  * BROWSER_MONTHLY_CAP minutes (default 50), checked against Browserbase's own usage API,
    which survives cold starts
"""
import hashlib
import ipaddress
import json
import os
import re
import socket
import sys
import threading
import time
from urllib.parse import urlparse

API = "https://api.browserbase.com/v1"

LOGIN_RE = re.compile(r"\b(sign[ -]?in|log[ -]?in|password|checkout|payment|card number)\b", re.I)


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def configured():
    return bool(os.environ.get("BROWSERBASE_API_KEY", "").strip()
                and os.environ.get("BROWSERBASE_PROJECT_ID", "").strip())


def _headers():
    return {"X-BB-API-Key": os.environ["BROWSERBASE_API_KEY"].strip(), "Content-Type": "application/json"}


def _pid():
    return os.environ["BROWSERBASE_PROJECT_ID"].strip()


# ---------------------------------------------------------------- URL safety
def url_problem(url):
    """None if the URL is a public http(s) address, else a short reason."""
    try:
        u = urlparse(str(url).strip())
    except ValueError:
        return "that is not a valid URL"
    if u.scheme not in ("http", "https"):
        return "only public http and https pages can be opened"
    host = (u.hostname or "").lower()
    if not host or host == "localhost" or host.endswith(".localhost") or host.endswith(".internal") \
            or host.endswith(".local"):
        return "local and internal addresses are blocked"
    try:
        addrs = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addrs = {ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, None)}
        except (socket.gaierror, UnicodeError, ValueError):
            return None  # let the browser report it; it can't reach a private host by a public name
    for a in addrs:
        if a.is_private or a.is_loopback or a.is_link_local or a.is_reserved or a.is_multicast \
                or a.is_unspecified:
            return "private network addresses are blocked"
    return None


# ---------------------------------------------------------------- spending guards
_lock = threading.Lock()
_per_ip = {}       # (day, ip_hash) -> count
_global = {}       # day -> count
_usage_cache = {"t": 0.0, "minutes": None}


def ip_hash(ip):
    return hashlib.sha256(("tinymuse:" + str(ip)).encode()).hexdigest()[:10]


def monthly_minutes():
    """Browser minutes used this billing period, from Browserbase (cached 60 s)."""
    import httpx
    if time.time() - _usage_cache["t"] < 60 and _usage_cache["minutes"] is not None:
        return _usage_cache["minutes"]
    r = httpx.get(f"{API}/projects/{_pid()}/usage", headers=_headers(), timeout=10)
    r.raise_for_status()
    _usage_cache.update(t=time.time(), minutes=float(r.json().get("browserMinutes") or 0))
    return _usage_cache["minutes"]


def check_budget(ip):
    """None if a new session may start, else (reason_code, visitor-facing reason)."""
    day = time.strftime("%Y-%m-%d", time.gmtime())
    key = (day, ip_hash(ip))
    with _lock:
        if _per_ip.get(key, 0) >= env_int("BROWSER_PER_IP_PER_DAY", 3):
            return "per_ip", "you've used today's live browser sessions for this demo"
        if _global.get(day, 0) >= env_int("BROWSER_GLOBAL_PER_DAY", 20):
            return "global", "the demo's live browser has used its sessions for today"
    try:
        used = monthly_minutes()
    except Exception as e:  # noqa: BLE001  can't confirm budget: stay safe
        print(f"tinymuse: browser usage check failed: {type(e).__name__}", file=sys.stderr, flush=True)
        return "usage_unknown", "the live browser couldn't confirm its monthly budget"
    if used >= env_int("BROWSER_MONTHLY_CAP", 50):
        return "monthly", "the live browser has used this month's free minutes"
    return None


def count_session(ip):
    day = time.strftime("%Y-%m-%d", time.gmtime())
    with _lock:
        if len(_per_ip) > 5000:
            _per_ip.clear()
        _per_ip[(day, ip_hash(ip))] = _per_ip.get((day, ip_hash(ip)), 0) + 1
        _global[day] = _global.get(day, 0) + 1
        _usage_cache["t"] = 0  # re-read usage next time


# ---------------------------------------------------------------- CDP client
class CDP:
    """Just enough of the DevTools protocol over one websocket (flattened target sessions)."""

    def __init__(self, ws_url):
        from websockets.sync.client import connect
        self.ws = connect(ws_url, max_size=20 * 1024 * 1024, open_timeout=20)
        self.n = 0
        self.sid = None

    def send(self, method, params=None, timeout=25, browser_level=False):
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params or {}}
        if self.sid and not browser_level:
            msg["sessionId"] = self.sid
        self.ws.send(json.dumps(msg))
        end = time.time() + timeout
        while True:
            left = end - time.time()
            if left <= 0:
                raise TimeoutError(f"{method} timed out")
            data = json.loads(self.ws.recv(timeout=left))
            if data.get("id") == self.n:
                if "error" in data:
                    raise RuntimeError(f"{method}: {data['error'].get('message', 'error')}")
                return data.get("result", {})

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


JS_TEXT = """(() => {
  const t = (document.body && document.body.innerText) || '';
  const items = [];
  for (const el of document.querySelectorAll('a[href],button,[role=button],input[type=submit],input[type=button]')) {
    const s = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
    if (s && s.length < 60 && !items.includes(s)) items.push(s);
    if (items.length >= 15) break;
  }
  const fields = [];
  for (const el of document.querySelectorAll('input:not([type=hidden]),textarea,select')) {
    const s = (el.getAttribute('aria-label') || el.placeholder || el.name || el.id || el.type || '').trim();
    if (s && fields.length < 10) fields.push(s.slice(0, 40));
  }
  const sensitive = !!document.querySelector('input[type=password],input[autocomplete^=cc-],input[name*=card i],input[name*=cvv i],input[name*=cvc i]');
  return {title: document.title, url: location.href, text: t, clickable: items, fields, sensitive};
})()"""

JS_FIND = """(target, mode) => {
  const norm = s => (s || '').trim().replace(/\\s+/g, ' ').toLowerCase();
  const want = norm(target);
  let el = null;
  try { if (/^[#.\\[]|^[a-z]+[#.\\[]/i.test(target)) el = document.querySelector(target); } catch (e) {}
  if (!el) {
    const sel = mode === 'type' ? 'input:not([type=hidden]),textarea,[contenteditable=true]'
      : 'a,button,[role=button],[role=link],[role=tab],[role=menuitem],input[type=submit],input[type=button],label,summary';
    let best = null, bestScore = 0;
    for (const c of document.querySelectorAll(sel)) {
      const lab = c.labels && c.labels[0] ? c.labels[0].innerText : '';
      const names = [c.innerText, c.value, c.getAttribute('aria-label'), c.placeholder, c.name, c.title, lab].map(norm);
      for (const n of names) {
        if (!n) continue;
        const score = n === want ? 3 : (n.startsWith(want) ? 2 : (n.includes(want) ? 1 : 0));
        if (score > bestScore) { best = c; bestScore = score; }
      }
    }
    el = best;
    if (!el && mode === 'type') el = document.querySelector('input[type=search],input[type=text],textarea');
  }
  if (!el) return {found: false};
  const sensitive = el.type === 'password' || /^cc-/.test(el.autocomplete || '') ||
    /card|cvv|cvc|iban|otp|passcode/i.test((el.name || '') + ' ' + (el.id || '') + ' ' + (el.autocomplete || ''));
  el.scrollIntoView({block: 'center'});
  if (mode === 'type') { if (sensitive) return {found: true, sensitive: true}; el.focus(); if ('value' in el) el.value = ''; }
  else el.click();
  return {found: true, sensitive, label: norm(el.innerText || el.value || el.getAttribute('aria-label') || el.placeholder || '').slice(0, 60)};
}"""

CARD_RE = re.compile(r"(?:\d[ -]?){13,19}")


class CloudBrowser:
    """One Browserbase session for one chat turn."""

    def __init__(self, emit, ip):
        import httpx
        self.emit = emit
        self.limit_s = env_int("BROWSER_SESSION_SECONDS", 120)
        body = {"projectId": _pid(), "timeout": self.limit_s, "keepAlive": False,
                # visitors may type into the live view; never keep recordings of that
                "browserSettings": {"recordSession": False, "logSession": False},
                "userMetadata": {"app": "tinymuse"}}
        r = httpx.post(f"{API}/sessions", headers=_headers(), json=body, timeout=20)
        if r.status_code >= 400:
            raise RuntimeError(f"Browserbase refused a new session (HTTP {r.status_code})")
        s = r.json()
        self.id, self.started = s["id"], time.time()
        count_session(ip)
        self.cdp = None
        try:
            self.cdp = CDP(s["connectUrl"])
            targets = self.cdp.send("Target.getTargets", browser_level=True).get("targetInfos", [])
            pages = [t for t in targets if t.get("type") == "page"]
            tid = pages[0]["targetId"] if pages else \
                self.cdp.send("Target.createTarget", {"url": "about:blank"}, browser_level=True)["targetId"]
            self.cdp.sid = self.cdp.send("Target.attachToTarget", {"targetId": tid, "flatten": True},
                                         browser_level=True)["sessionId"]
            self.cdp.send("Page.enable")
            self.cdp.send("Emulation.setDeviceMetricsOverride",
                          {"width": 1280, "height": 800, "deviceScaleFactor": 1, "mobile": False})
            dbg = httpx.get(f"{API}/sessions/{self.id}/debug", headers=_headers(), timeout=15).json()
            live = next((p.get("debuggerFullscreenUrl") for p in dbg.get("pages", []) if p.get("id") == tid),
                        dbg.get("debuggerFullscreenUrl"))
        except Exception:
            self.close(final_shot=False)
            raise
        self.live = live
        self.done_flag = False
        emit("browser_live", session=self.id, live=live, seconds=self.limit_s)
        print(f"tinymuse: browser session start ip={ip_hash(ip)}", file=sys.stderr, flush=True)

    # -- helpers
    def left(self):
        return self.limit_s - (time.time() - self.started) - 5

    def _eval(self, expr, timeout=20):
        r = self.cdp.send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                               "awaitPromise": True}, timeout=timeout)
        if r.get("exceptionDetails"):
            raise RuntimeError("page script error")
        return r.get("result", {}).get("value")

    def _wait_loaded(self, max_s=15):
        end = time.time() + min(max_s, max(self.left(), 1))
        while time.time() < end:
            try:
                if self._eval("document.readyState", timeout=5) in ("interactive", "complete"):
                    time.sleep(0.6)
                    return
            except Exception:  # noqa: BLE001  navigation in progress
                pass
            time.sleep(0.4)

    def _state(self, chars=3000):
        s = self._eval(JS_TEXT) or {}
        bad = url_problem(s.get("url", "")) if str(s.get("url", "")).startswith("http") else None
        if bad:
            self._eval("location.href='about:blank'")
            return "That page redirected to a blocked address, so I left it."
        text = re.sub(r"\n{3,}", "\n\n", s.get("text", ""))[:chars]
        out = f"URL: {s.get('url')}\nTitle: {s.get('title')}\n\n{text}"
        if s.get("clickable"):
            out += "\n\nClickable: " + " | ".join(s["clickable"])
        if s.get("fields"):
            out += "\nFields: " + " | ".join(s["fields"])
        if s.get("sensitive") or LOGIN_RE.search(s.get("title", "")):
            out += ("\n\nThis page asks for a password or payment details. Never fill those in: "
                    "call browser_action with action=hand_over so the visitor can take control.")
        self.emit("browser_page", session=self.id, url=s.get("url"), title=s.get("title"))
        return out

    def shot(self):
        r = self.cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 45}, timeout=20)
        self.emit("browser_shot", session=self.id, image="data:image/jpeg;base64," + r["data"])

    # -- actions
    def open(self, url):
        bad = url_problem(url)
        if bad:
            return f"Refused: {bad}."
        self.cdp.send("Page.navigate", {"url": url}, timeout=20)
        self._wait_loaded()
        return self._state()

    def act(self, action, target="", text=""):
        action = (action or "").strip().lower().replace(" ", "_")
        if self.left() <= 0:
            return "The browser session's time is up. Answer with what you have."
        if action in ("read", "read_page"):
            return self._state()
        if action == "scroll":
            up = str(target).lower().startswith("up")
            self._eval(f"window.scrollBy(0, {'-' if up else ''}Math.round(innerHeight*0.8))")
            time.sleep(0.4)
            return self._state(1500)
        if action == "back":
            self._eval("history.back()")
            self._wait_loaded(8)
            return self._state()
        if action == "screenshot":
            self.shot()
            return "A screenshot was shown to the visitor."
        if action == "click":
            r = self._eval(f"({JS_FIND})({json.dumps(str(target))}, 'click')") or {}
            if not r.get("found"):
                return f"Nothing clickable matched {target!r}. Read the page and use the exact visible text."
            self._wait_loaded(8)
            return f"Clicked {r.get('label') or target!r}.\n\n" + self._state(2000)
        if action in ("type", "type_text"):
            if CARD_RE.search(str(text)):
                return "Refused: that looks like a card number. Never type payment details; use hand_over."
            r = self._eval(f"({JS_FIND})({json.dumps(str(target))}, 'type')") or {}
            if not r.get("found"):
                return f"No text field matched {target!r}."
            if r.get("sensitive"):
                return ("Refused: that is a password or payment field. Never fill those in. "
                        "Call browser_action with action=hand_over so the visitor can do it themselves.")
            self.cdp.send("Input.insertText", {"text": str(text)[:500]})
            return f"Typed into {r.get('label') or target!r}. Use press_enter or click a button to submit."
        if action in ("press_enter", "enter", "submit"):
            for kind in ("keyDown", "keyUp"):
                self.cdp.send("Input.dispatchKeyEvent", {"type": kind, "key": "Enter", "code": "Enter",
                                                         "windowsVirtualKeyCode": 13, "text": "\r"})
            self._wait_loaded(10)
            return self._state(2000)
        if action == "hand_over":
            return self.hand_over(text or target)
        return ("Unknown action. Use one of: read, click, type, press_enter, scroll, back, "
                "screenshot, hand_over.")

    def hand_over(self, why=""):
        """Let the visitor drive (sign-ins, payments). Wait until the sensitive form is gone,
        the visitor taps Done, or the session runs low on time."""
        wait = min(env_int("BROWSER_TAKEOVER_SECONDS", 60), max(int(self.left()) - 10, 0))
        self.emit("takeover", session=self.id, live=self.live, seconds=wait,
                  text=(str(why)[:200] or "This step needs you.") +
                  " Take control and do it yourself. This is a public demo, so don't use a real password.")
        if wait <= 0:
            return "No time left for a hand-over. Tell the visitor to try it on the site directly."
        start_url = (self._eval("location.href") or "")
        end = time.time() + wait
        while time.time() < end:
            if DONE.pop(self.id, False):
                return "The visitor finished and tapped Done.\n\n" + self._state(2000)
            try:
                s = self._eval("({u: location.href, p: !!document.querySelector('input[type=password]')})", 5)
                if s and s["u"] != start_url and not s["p"]:
                    time.sleep(1)
                    return "The visitor moved past that step.\n\n" + self._state(2000)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(2)
        return "The visitor didn't finish in time. Tell them they can do this step on the site directly."

    def close(self, final_shot=True):
        try:
            if final_shot and self.cdp and self.left() > -5:
                self.shot()
        except Exception:  # noqa: BLE001
            pass
        if self.cdp:
            self.cdp.close()
        try:
            import httpx
            httpx.post(f"{API}/sessions/{self.id}", headers=_headers(),
                       json={"projectId": _pid(), "status": "REQUEST_RELEASE"}, timeout=10)
        except Exception as e:  # noqa: BLE001
            print(f"tinymuse: browser release failed: {type(e).__name__}", file=sys.stderr, flush=True)
        secs = round(time.time() - self.started)
        self.emit("browser_closed", session=self.id, seconds=secs)
        print(f"tinymuse: browser session end seconds={secs}", file=sys.stderr, flush=True)


DONE = {}  # session id -> True when the visitor taps Done (same instance only; else the wait times out)


def for_chat(chat, create=True):
    """The turn's browser, opened on first use. Returns (browser or None, problem or None)."""
    b = getattr(chat, "_cloud_browser", None)
    if b or not create:
        return b, None
    if getattr(chat, "_browser_used", False):
        return None, "only one browser session per message"
    ip = getattr(chat, "client_ip", "?")
    blocked = check_budget(ip)
    if blocked:
        chat.emit("browser_off", reason=blocked[0], text=blocked[1])
        chat.blocked_reason = blocked[0]
        return None, blocked[1]
    chat._browser_used = True
    try:
        b = CloudBrowser(chat.emit, ip)
    except Exception as e:  # noqa: BLE001
        print(f"tinymuse: browser session failed: {type(e).__name__}: {str(e)[:120]}", file=sys.stderr, flush=True)
        chat.emit("browser_off", reason="start_failed", text="the live browser couldn't start")
        chat.blocked_reason = "start_failed"
        return None, "the live browser couldn't start"
    chat._cloud_browser = b
    return b, None


def close_for(chat):
    b = getattr(chat, "_cloud_browser", None)
    chat._cloud_browser = None
    chat._browser_used = False
    if b:
        b.close()
