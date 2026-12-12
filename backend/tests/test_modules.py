"""«Under revision» switches in ME, all ON by default (for the media launch the site focuses on the AI analyzer):
* smas_disabled — an ordinary user is refused a SMAS claim on BOTH /api/lawyer/analyze and /analyze-stream
  (403 «smas_disabled» before the daily-limit lookup and any AI call; a second guard right before Gemini);
* sos_disabled — new SOS alerts, photo reports and new subscriptions (site e-mail, Telegram bot) are refused
  (403 «sos_disabled»), the administrator keeps them; the feeds stay readable; unsubscribing (link, one-click,
  /stop in the bot) always works; during sleep mode SOS is no longer open for ordinary users;
* victories_submit_disabled — a user's new story for the «Victory feed» is refused (403), the feed stays open,
  the administrator can still publish.
Real ASGI app, mocked Gemini / e-mail / Telegram, throw-away DB: python test_modules.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import json
import os
import re
import tempfile

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"),
                   "GEOIP_PATH": "/nonexistent.mmdb", "GEMINI_API_KEY": "", "TELEGRAM_BOT_TOKEN": "123456:TEST",
                   "TELEGRAM_BOT_USERNAME": "khalen_sos_test_bot", "TELEGRAM_WEBHOOK_SECRET": "hook-secret"})
import httpx  # noqa: E402

import app  # noqa: E402
import gemini  # noqa: E402
import mailer  # noqa: E402
from messages import MESSAGES  # noqa: E402

app._init_db()
fails = []
MAILS, GEM, TG = [], [], []


def transport(request):
    """Resend (e-mail) and the Telegram Bot API share mailer._transport in the app."""
    if "api.telegram.org" in str(request.url):
        TG.append((request.url.path.rsplit("/", 1)[-1], json.loads(request.content or b"{}")))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
    MAILS.append(json.loads(request.content or b"{}"))
    return httpx.Response(200, json={"id": "m"})


mailer._transport = httpx.MockTransport(transport)
mailer.RESEND_API_KEY = "re_test"

RESULT = {
    "status": "in_scope", "area": "none", "subject": "Ремонт дороги",
    "demand_matrix": [{"demand": "Ремонт дороги", "response": "При наличии финансирования", "verdict": "formal"}],
    "checks": [{"check": "deadlines", "status": "violation", "finding": "Сроки не названы (ст. 76 АППК РК)."}],
    "classification": {"category": "Благоустройство", "branch": "Административное право", "adilet_section": "АППК РК"},
    "analysis": "Госорган не ответил по существу (ст. 79 АППК РК).",
    "articles": [{"act_name": "Административный процедурно-процессуальный кодекс Республики Казахстан", "article": "ст. 79",
                  "violation_reason": "Нет ответа по существу.", "adilet_url": "https://adilet.zan.kz/rus/docs/K2000000350"}],
    "draft_document": "Проект документа. Прошу обязать акимат дать ответ по существу.",
}


def gemini_api(request):
    GEM.append(json.loads(request.content))
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(RESULT, ensure_ascii=False)}]}}]})


gemini._transport = httpx.MockTransport(gemini_api)
gemini.API_KEY = "test-gemini-key"


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


async def _call(method, path, body=None, cookie=None, headers=()):
    raw = json.dumps(body).encode() if body is not None else b""
    p, _, q = path.partition("?")
    hdrs = [(b"host", b"test"), (b"content-type", b"application/json")] + [(k.encode(), v.encode()) for k, v in headers]
    if cookie:
        hdrs.append((b"cookie", f"khalen_token={cookie}".encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": p, "raw_path": p.encode(), "query_string": q.encode(), "root_path": "", "headers": hdrs,
             "client": ("127.0.0.1", 1), "server": ("test", 80)}
    out = {"body": b""}
    done = False

    async def receive():
        nonlocal done
        if done:
            await asyncio.sleep(3600)
        done = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    await app.app(scope, receive, send)
    return out["status"], out["body"]


def call(method, path, body=None, cookie=None, headers=()):
    s, raw = asyncio.run(_call(method, path, body, cookie, headers))
    try:
        return s, json.loads(raw) if raw else None
    except ValueError:
        return s, raw


def user(name):
    with app.db() as c:
        app.create_account(c, name, app.bcrypt.hashpw(b"Str0ng-pass", app.bcrypt.gensalt(4)).decode())
    with app.db() as c:
        uid = c.execute("SELECT id FROM users WHERE username_lc = ?", (name,)).fetchone()["id"]
    return uid, app._issue_token(app.Response(), uid)


def verify_email(tok, email):
    call("POST", "/api/me/verify/email", {"email": email}, tok)
    code = re.search(r"Khalen K: (\d{6})", MAILS[-1]["text"]).group(1)
    return call("POST", "/api/me/verify/email/confirm", {"code": code}, tok)


def count(sql, *args):
    with app.db() as c:
        return c.execute(sql, args).fetchone()[0]


# ---------------------------------------------------------------- accounts
uU, tU = user("mod_user")
s, d = verify_email(tU, "mod-user@mail.kz")
check("ordinary user: contact confirmed", s == 200 and d.get("contact_verified"), (s, d))
with app.db() as c:
    admin_id = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                         "created_at, is_admin) VALUES ('khalen','khalen',?,0,?,?,1)",
                         (app.bcrypt.hashpw(b"Admin-pass-123", app.bcrypt.gensalt(4)).decode(), app._today(),
                          app._iso(app._utcnow()))).lastrowid
tA = app._issue_token(app.Response(), admin_id)
call("POST", "/api/consent", {"accept": True}, tA)

# ---------------------------------------------------------------- 0. defaults: every switch ON in the DB
with app.db() as c:
    st = dict(c.execute("SELECT key, value FROM settings").fetchall())
check("settings rows written at start-up: smas_disabled = sos_disabled = victories_submit_disabled = '1'",
      st.get("smas_disabled") == "1" and st.get("sos_disabled") == "1" and st.get("victories_submit_disabled") == "1", st)
s, d = call("GET", "/api/status")
check("/api/status: smas_disabled, sos_disabled, victories_submit_disabled = true",
      s == 200 and d["smas_disabled"] is True and d["sos_disabled"] is True and d["victories_submit_disabled"] is True, d)
check("/api/sos/config: sos_disabled = true", call("GET", "/api/sos/config")[1].get("sos_disabled") is True)
check("messages: sos_disabled / victories_submit_disabled in KZ / RU / EN",
      all(lg in MESSAGES[k] for k in ("sos_disabled", "victories_submit_disabled", "smas_disabled") for lg in ("kk", "ru", "en")))

# ---------------------------------------------------------------- 1. SMAS: both endpoints, before limits and AI
APP_TXT = ("Прошу провести ремонт дороги по улице Абая и установить освещение во дворе. "
           "Прошу также разъяснить сроки вывоза мусора в нашем микрорайоне.")
RESP_TXT = ("Ваше обращение рассмотрено. Сообщаем, что ремонт дороги будет проведён при наличии финансирования. "
            "Разъясняем, что вопрос рассмотрен в пределах компетенции.")
body = {"application": APP_TXT, "response": RESP_TXT, "target_type": "smas"}
app.AI_PER_DAY, keep_limit = 0, app.AI_PER_DAY        # the limit is used up: SMAS must still answer 403, not 429
GEM.clear()
for path in ("/api/lawyer/analyze", "/api/lawyer/analyze-stream"):
    s, d = call("POST", path, body, tU)
    check(f"{path}: SMAS refused 403 smas_disabled FIRST (before the daily-limit check)",
          s == 403 and isinstance(d, dict) and d.get("code") == "smas_disabled", (s, d))
app.AI_PER_DAY = keep_limit
s, d = call("POST", "/api/lawyer/analyze", {**body, "application": "", "response": "коротко"}, tU)
check("…even an otherwise invalid SMAS request (too short) -> 403, not 400", s == 403 and d.get("code") == "smas_disabled", (s, d))
check("…no Gemini call, nothing charged, nothing stored", not GEM and count("SELECT daily_requests_used FROM users WHERE id = ?", uU) == 0
      and count("SELECT COUNT(*) FROM user_legal_docs") == 0, (len(GEM),))


# second guard inside the run: the switch turned on after _analyze_prepare
async def late_switch():
    app.set_smas_disabled(False)
    prep = app._analyze_prepare(app.AnalyzeIn(**body), row_of(uU))
    app.set_smas_disabled(True)
    return await app._analyze_run(prep, row_of(uU), "ru")


def row_of(uid):
    with app.db() as c:
        return c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


GEM.clear()
status, payload = asyncio.run(late_switch())
check("_analyze_run: switched on while the request waited -> 403 smas_disabled, no Gemini call",
      status == 403 and payload.get("code") == "smas_disabled" and not GEM, (status, payload, len(GEM)))
s, d = call("POST", "/api/lawyer/analyze", {**body, "target_type": "complaint"}, tU)
check("complaint still works for the user", s == 200 and d.get("status") == "in_scope", (s, d))
s, d = call("POST", "/api/lawyer/analyze", body, tA)
check("the administrator generates SMAS claims", s == 200 and d.get("target_type") == "smas", (s, d))

# ---------------------------------------------------------------- 2. SOS: create / report / subscribe refused
# AI anti-spam (v78): this suite does not test the moderation — every check answers «ok»
import gemini as _gm  # noqa: E402


async def _mod_ok(*_a, **_k):
    return {"verdict": "ok", "category": "none", "confidence": 0.99, "reason": "ok", "model": "mock"}


_gm.moderate = _mod_ok

alert = {"region": "ala", "category": "injured", "landmark": "Парк у входа", "description": "Раненая собака, хромает у входа.",
         "contact_info": "+7 701 000 00 00", "consent": True}
s, d = call("POST", "/api/sos", alert, tU)
check("user: new SOS alert -> 403 sos_disabled", s == 403 and d.get("code") == "sos_disabled", (s, d))
check("…in the user's language (kk)", call("POST", "/api/sos", alert, tU, headers=[("x-lang", "kk")])[1].get("detail")
      == MESSAGES["sos_disabled"]["kk"])
MAILS.clear(); TG.clear()
s, d = call("POST", "/api/sos", alert, tA)
check("administrator: test alert created (201)", s == 201 and d.get("id"), (s, d))
aid = d.get("id")
check("…and NOT broadcast to volunteers while under revision", not MAILS and not [m for m in TG if m[0] == "sendMessage"], (MAILS, TG))
s, d = call("POST", f"/api/sos/{aid}/report", {"text": "Собаку забрали в приют, лечим.", "photos": []}, tU)
check("user: closing with a photo report -> 403 sos_disabled", s == 403 and d.get("code") == "sos_disabled", (s, d))
sub = {"region": "ala", "email": "new-volunteer@mail.kz", "consent": True}
s, d = call("POST", "/api/sos/subscribe", sub)
check("guest: new e-mail subscription -> 403 sos_disabled", s == 403 and d.get("code") == "sos_disabled", (s, d))
s, d = call("POST", "/api/sos/subscribe", sub, tU)
check("user: new e-mail subscription -> 403 sos_disabled", s == 403 and d.get("code") == "sos_disabled", (s, d))
MAILS.clear()
s, d = call("POST", "/api/sos/subscribe", {**sub, "email": "admin-test@mail.kz"}, tA)
check("administrator: subscription accepted (202) for tests", s == 202 and MAILS, (s, d, len(MAILS)))
s, d = call("GET", "/api/sos?view=active")
check("feeds stay readable: GET /api/sos lists the admin's alert", s == 200 and any(a["id"] == aid for a in d), (s, d))

# a pending subscription is not activated by its link while under revision
with app.db() as c:
    tok = c.execute("SELECT verify_token FROM sos_volunteers WHERE destination = 'admin-test@mail.kz'").fetchone()[0]
s, _ = call("GET", f"/api/sos/verify?token={tok}")
check("verify link while under revision -> redirect «paused», still pending",
      s == 303 and count("SELECT is_verified FROM sos_volunteers WHERE destination = 'admin-test@mail.kz'") == 0, s)

# unsubscribing always works (link + one-click)
with app.db() as c:
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at) "
              "VALUES ('ala', 'email', 'old@mail.kz', 'self', 1, 'unsub-tok-1', ?)", (app._now_iso(),))
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at) "
              "VALUES ('ala', 'email', 'old2@mail.kz', 'self', 1, 'unsub-tok-2', ?)", (app._now_iso(),))
s, _ = call("GET", "/api/sos/unsubscribe?token=unsub-tok-1")
check("GET /api/sos/unsubscribe works while under revision", s == 303 and count(
    "SELECT COUNT(*) FROM sos_volunteers WHERE destination = 'old@mail.kz'") == 0, s)
s, d = call("POST", "/api/sos/unsubscribe?token=unsub-tok-2")
check("POST one-click unsubscribe works while under revision", s == 200 and d == {"unsubscribed": True}
      and count("SELECT COUNT(*) FROM sos_volunteers WHERE destination = 'old2@mail.kz'") == 0, (s, d))

# Telegram bot: no new subscriptions, /stop works
HOOK = [("x-telegram-bot-api-secret-token", "hook-secret")]
CHAT = 555000111


def msg(text):
    return {"update_id": 1, "message": {"message_id": 1, "chat": {"id": CHAT, "type": "private"},
                                        "from": {"language_code": "ru"}, "text": text}}


TG.clear()
call("POST", "/api/telegram/webhook", msg("/start ru_ala"), headers=HOOK)
check("bot: deep-link subscription refused with the «under revision» message, nothing stored",
      count("SELECT COUNT(*) FROM sos_volunteers WHERE channel = 'telegram'") == 0
      and any(m == "sendMessage" and "на доработке" in p.get("text", "") for m, p in TG), TG)
TG.clear()
call("POST", "/api/telegram/webhook", {"update_id": 2, "callback_query": {
    "id": "cq1", "data": "r:ru:ala", "message": {"message_id": 5, "chat": {"id": CHAT, "type": "private"}}}}, headers=HOOK)
check("bot: region button refused too", count("SELECT COUNT(*) FROM sos_volunteers WHERE channel = 'telegram'") == 0
      and any(m == "editMessageText" and "на доработке" in p.get("text", "") for m, p in TG), TG)
with app.db() as c:
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at, lang) "
              "VALUES ('ala', 'telegram', ?, 'self', 1, 'tg-unsub', ?, 'ru')", (str(CHAT), app._now_iso()))
call("POST", "/api/telegram/webhook", msg("/stop"), headers=HOOK)
check("bot: /stop unsubscribes while under revision", count("SELECT COUNT(*) FROM sos_volunteers WHERE channel = 'telegram'") == 0)

# sleep mode: SOS is no longer open for ordinary users; unsubscribe and the webhook stay open
app.set_sleep(True)
check("sleep + SOS under revision: GET /api/sos -> 503 for a guest", call("GET", "/api/sos")[0] == 503)
check("…/api/register (opened only for SOS) -> 503", call("POST", "/api/register", {"username": "x"})[0] == 503)
check("…the administrator still reaches SOS", call("GET", "/api/sos", cookie=tA)[0] == 200)
check("…unsubscribe stays open", call("GET", "/api/sos/unsubscribe?token=nope")[0] == 303)
check("…the Telegram webhook (/stop) stays open", call("POST", "/api/telegram/webhook", msg("/stop"), headers=HOOK)[0] == 200)
app.set_sos_disabled(False)
check("sleep + SOS switched on: GET /api/sos open again for a guest (24/7)", call("GET", "/api/sos")[0] == 200)
app.set_sos_disabled(True)
app.set_sleep(False)

# the ME switch
s, d = call("POST", "/api/admin/sos-mode", {"disabled": False}, tU)
check("ME sos-mode: a user -> 403", s == 403, s)
check("ME sos-mode: a guest -> 401", call("POST", "/api/admin/sos-mode", {"disabled": False})[0] == 401)
s, d = call("POST", "/api/admin/sos-mode", {"disabled": False}, tA)
check("ME sos-mode: the administrator switches SOS on", s == 200 and d == {"sos_disabled": False}
      and call("GET", "/api/status")[1]["sos_disabled"] is False, (s, d))
s, d = call("POST", "/api/sos", {**alert, "region": "ast"}, tU)
check("…then the user posts an alert (202: the AI check in the background)", s == 202, (s, d))
s, d = call("POST", "/api/admin/sos-mode", {"disabled": True}, tA)
check("…and back under revision", d == {"sos_disabled": True} and call("POST", "/api/sos", alert, tU)[0] == 403, d)

# ---------------------------------------------------------------- 3. Victory feed: new stories closed
story = {"title": "Акимат отремонтировал дорогу", "before": "Ответили формально, без сроков ремонта.",
         "after": "После жалобы дорогу отремонтировали за месяц.", "tags": [], "consent": True}
s, d = call("POST", "/api/victories", story, tU)
check("user: new story -> 403 victories_submit_disabled", s == 403 and d.get("code") == "victories_submit_disabled", (s, d))
check("…nothing stored", count("SELECT COUNT(*) FROM victories WHERE user_id = ?", uU) == 0)
s, d = call("POST", "/api/victories", story, tA)
check("administrator: publishes a story (201)", s == 201 and d.get("id"), (s, d))
s, d = call("GET", "/api/victories")
check("the feed stays open for reading (GET, guest)", s == 200 and any(v["title"] == story["title"] for v in d), (s, d))
check("ME victories-mode: a user -> 403", call("POST", "/api/admin/victories-mode", {"disabled": False}, tU)[0] == 403)
s, d = call("POST", "/api/admin/victories-mode", {"disabled": False}, tA)
check("ME victories-mode: switched off -> the user publishes (201)", d == {"victories_submit_disabled": False}
      and call("POST", "/api/victories", {**story, "title": "Вторая победа"}, tU)[0] == 201, d)
call("POST", "/api/admin/victories-mode", {"disabled": True}, tA)
check("…back to closed", call("GET", "/api/status")[1]["victories_submit_disabled"] is True)

# ---------------------------------------------------------------- 4. the page (CSP: no inline script / style)
web = open(os.path.join(_paths.WEB, "app.js"), encoding="utf-8").read()
html = open(os.path.join(_paths.WEB, "index.html"), encoding="utf-8").read()
i18n = open(os.path.join(_paths.WEB, "i18n.js"), encoding="utf-8").read()
check("ME: SOS and Victory-feed switches next to the SMAS one",
      'id="sos-mode-toggle"' in html and 'id="vict-mode-toggle"' in html and html.index('id="smas-card"') < html.index('id="sos-mode-card"'))
check("page: SMAS never sent while blocked (guard in the submit), SOS / share forms guarded too",
      "$('#d-target').value === 'smas' && smasOff" in web and "if (sosBlocked())" in web and "if (victBlocked())" in web)
check("page: «under revision» notes and badges", all(f'id="{i}"' in html for i in ("sos-paused", "share-closed", "eco-sos-text"))
      and 'data-wip="sos"' in html)
check("page: no «24/7» wording while SOS is under revision (static text neutral, banner / stub link hidden)",
      "круглосуточно</small>" not in html and "$('#maint-sos').hidden = sosOff" in web and "!sosOff);" in web)
check("i18n: wip / sos / share / switches in KZ / RU / EN",
      all(f"'{k}': {{ kk: " in i18n for k in ("wip.badge", "sos.paused", "share.closed", "sosMode.title", "victMode.title",
                                              "eco.sos.short")))
uijs = open(os.path.join(_paths.WEB, "ui.js"), encoding="utf-8").read()
css = open(os.path.join(_paths.WEB, "app.css"), encoding="utf-8").read()
sw = open(os.path.join(_paths.WEB, "sw.js"), encoding="utf-8").read()
head = html[:html.index("</head>")]
check("look / theme (v82): /ui.js runs in <head> before the stylesheet, from a file (CSP), cached by the service worker",
      re.search(r'<script src="/ui\.js\?v=\d+"></script>', head) is not None
      and head.index('src="/ui.js') < head.index('rel="stylesheet"') and "/ui.js?v=" in sw)
check("look / theme: kept in localStorage only (no fetch / cookie), modern + light by default, classic + dark",
      "localStorage" in uijs and "fetch(" not in uijs and "cookie" not in uijs.lower() and "XMLHttpRequest" not in uijs
      and "'khalen_ui_mode'" in uijs and "'khalen_theme_' + ui" in uijs and "ui === 'classic' ? 'dark' : 'light'" in uijs)
check("look / theme: switches in the header, the profile and the footer; CSS by html[data-ui] / [data-theme]",
      'id="theme-toggle"' in html and 'id="ui-settings"' in html and 'class="ui-mini"' in html
      and html.count('data-ui-set="modern"') >= 2 and html.count('data-ui-set="classic"') >= 2
      and 'data-theme-set="light"' in html and 'data-theme-set="dark"' in html
      and 'html[data-ui="modern"] {' in css and 'html[data-ui="modern"][data-theme="dark"] {' in css
      and 'html[data-theme="dark"] {' in css and ":root:not([data-theme])" in css
      and all(f"'{k}': {{ kk: " in i18n for k in ("ui.title", "ui.modern", "ui.classic", "ui.light", "ui.dark",
                                                  "ui.toDark", "ui.toLight", "ui.local", "ui.short")))
check("ME (v83): table() labels the cells (cards on a narrow screen), no forced nowrap on cells, two columns on a wide screen",
      "td.dataset.label = label" in web and "el.classList.add('rtable')" in web
      and "white-space:nowrap; }" not in css[css.index("table.data th, table.data td {"):][:120]
      and "td::before { content:attr(data-label)" in css and "#view-me:not([hidden]) { display:grid;" in css
      and len(re.findall(r'class="card[^"]*\bspan-2\b', html)) >= 5)
check("navigation (v84): one menu (class tabs kept) with groups, side menu / strip / sheet in «modern», bottom bar of 5",
      'class="tabs sidenav" id="sidenav"' in html and html.count('class="nav-group"') == 3
      and 'id="bottombar"' in html and html[html.index('id="bottombar"'):html.index('</nav>', html.index('id="bottombar"'))].count('<a ') == 4
      and 'id="nav-more"' in html and 'id="nav-burger"' in html and 'class="skip-link"' in html
      and ".nav-group { display:contents; }" in css and "html[data-ui=\"modern\"] .tabs.sidenav {" in css
      and "'khalen_nav_collapsed'" in uijs and "$$('.tabs a, .bottombar a')" in web
      and 'body.asleep-open .bottombar a:not([data-view="sos"])' in css)
check("hub (v85): «/» = the hub in the modern look, the analyser in the classic one; counters from the public lists only",
      "const VIEWS = ['home', 'lawyer'" in web and "const defaultView = () => (modernUi() ? 'home' : 'lawyer');" in web
      and "if (key === 'lawyer') return modernUi() ? null : '/';" in web and 'id="view-home"' in html
      and html.index('id="view-home"') < html.index('id="view-lawyer"') and 'id="eco"' in html
      and "safe('sos?view=active')" in web and "safe('victories?limit=100')" in web and "hubCount(" in web
      and "api('hub" not in web and 'html[data-ui="modern"] #view-lawyer > #eco { display:none; }' in css)
_plain = ["eco.web.p2", "eco.apk.badge", "eco.apk.title", "law.aiTitle", "prog.sanitize", "prog.qualify", "prog.verify",
          "reg.hashNote", "reset.lead", "sos.contactGone", "lock.verify", "p.methodGoogle", "sup.needContact", "res.saved",
          "v.privacy"]
_lines = [ln for ln in i18n.splitlines() if any(ln.startswith(f"  '{k}': {{") for k in _plain)]
check("plain language (v86): the user-facing strings carry no jargon (Zero-PII, HMAC, SHA-256, «детерминированный», ПДн)",
      len(_lines) == len(_plain) and not any(w in ln for ln in _lines
                                                for w in ("Zero-PII", "Zero-Server", "HMAC", "SHA-256", "етерминир", "ПДн", "хеш")))
check("v87/v88: one project registry + auto-fill grid + type filters / search, Arnur counter is a number, ME tables follow their block width",
      "const PROJECTS = [" in web and ".hub-grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(290px, 1fr));" in css
      and all(f'data-hub-filter="{f}"' in html for f in ("all", "web", "app", "docs")) and 'id="hub-search"' in html
      and 'id="hub-catalog"' in html and 'data-scroll="hub-catalog"' in html and "class=\"hub-card" not in html
      and all(f"href: '{u}'" in web for u in ("#lawyer", "#sos", "/victories", "/arnur", "/kai/appk/", "/kchat/"))
      and all(f"'hub.f.{f}': {{ kk: " in i18n for f in ("all", "web", "app", "docs"))
      and "$('#hub-arnur').textContent = list(arn) ? fmtNum(list(arn).length) : '—';" in web
      and "#view-me article.card { container-type:inline-size; }" in css and "@container (max-width: 760px)" in css
      and "x.snippet.slice(0, 180)" in web and "Гражданская инициатива" not in html[html.index('id="view-home"'):html.index('id="view-lawyer"')])
_me = html[html.index('id="view-me"'):html.index('id="view-account"')]
check("ME (v88): overview + one full-width screen per heavy module, every old block id kept, badges mirrored",
      'data-me-screen="overview"' in html and all(f'data-me-go="{x}"' in _me for x in ("overview", "spam", "sos", "vol", "arnur", "support", "wins"))
      and all(f'id="{x}"' in _me for x in ("sleep-card", "smas-card", "sos-mode-card", "vict-mode-card", "admin-cards", "admin-days",
                                          "spam-admin", "mod-admin", "sos-admin-active", "sos-admin-reports", "sos-admin", "arnur-admin",
                                          "support-admin", "admin-victories"))
      and _me.count('data-me-part="overview"') == 9 and "function meScreen(name)" in web and "function mirrorMeBadges()" in web
      and '#view-me[data-me-screen="wins"] > .me-part:not([data-me-part="wins"])' in css)
check("v89: hub polish — the Arnur counter is a number like the others, no 2-line cut in the project cards, the catalogue head aligned",
      ".hub-stat.hs-arnur b { font-size:16px" not in css and "-webkit-line-clamp:2" not in css.split(".proj-desc")[1][:200]
      and ".hub-catalog-head { display:flex; flex-direction:column;" in css and "GTA 6" in i18n)
check("v89: the glowing «Support» button — header (short label under 430 px), menu item, after the analyser / SOS result, hub banner",
      "@keyframes donate-glow" in css and "prefers-reduced-motion: reduce) { .btn-donate-glow" in css
      and 'class="btn-donate-glow top-donate" href="#support"' in html and 'class="nav-support donate-nav"' in html
      and 'id="sos-donate"' in html and "hub-support-go btn-donate-glow" in html and "donatePlaque('donate.plaque')" in web
      and all(f"'{k}'" in i18n for k in ("donate.short", "donate.plaque", "donate.plaqueSos", "foot.supportPlain")))
check("v89: SOS form asks for a confirmed e-mail / Telegram before sending (server: 403 contact_required)",
      "t('sos.needContact')" in web and "'sos.needContact'" in i18n)
check("CSP: no inline <script> code or style= attributes added",
      not re.search(r"<script(?![^>]*\b(src|type=\"application/ld\+json\"))[^>]*>", html) and " style=" not in html)

# ---------------------------------------------------------------- 5. K-Ai APPK (Android) in final testing, as K-Chat
appk = open(os.path.join(_paths.WEB, "kai", "appk", "index.html"), encoding="utf-8").read()
nginx = open(os.path.join(_paths.WEB, "..", "deploy", "nginx", "khalen-app.conf"), encoding="utf-8").read()
card = html[html.index('eco-dl-page" href="/kai/appk/"') - 120: html.index('eco-dl-page" href="/kai/appk/"') + 900]
check("home: the K-Ai APPK card links to its description page with the same «In development · Soon» badge as K-Chat",
      "eco-dl-soon" in card and 'data-i18n="eco.apk.soon"' in card and "eco-apk-badge" not in html and "Android · APK" not in html, card)
kc = html[html.index('eco-dl-page" href="/kchat/"') - 120: html.index('eco-dl-page" href="/kchat/"') + 900]
check("home: the K-Chat card is a link to /kchat/ too, same «soon» badge, no longer a disabled group",
      "eco-dl-soon eco-dl-page" in kc and 'data-i18n="eco.apk.soon"' in kc and 'aria-disabled="true"' not in html, kc)
check("/kchat/ keeps its plaque, nginx keeps 403 for the K-Chat APK",
      "kc-soon" in open(os.path.join(_paths.WEB, "kchat", "index.html"), encoding="utf-8").read()
      and "return 403;" in nginx[nginx.index("location ^~ /kchat/"):nginx.index("location = /kai/appk {")])
check("home: no direct .apk link anywhere on the page", ".apk\"" not in html and ".apk'" not in html)
check("i18n: eco.apk.kaiSoon / new eco.apk.note in KZ / RU / EN",
      "'eco.apk.kaiSoon': { kk: " in i18n and "Нажмите «Скачать»" not in i18n and "нажмите «Скачать»" not in i18n)
check("/kai/appk/: no download button / .apk link, «В разработке · Скоро» plaque, description kept",
      ".apk\" download" not in appk and 'class="note warn ka-soon"' in appk and "В разработке · Скоро" in appk
      and "Как пользоваться" in appk and "Zero-Server" in appk)
blk = nginx[nginx.index("location ^~ /kai/appk/"):]
blk = blk[:blk.index("location = /m ")]
check("nginx: direct .apk under /kai/appk/ -> 403 (like /kchat/), version.json location untouched",
      "return 403;" in blk and "Content-Disposition" not in blk and "location = /kai/appk/version.json" in nginx)
check("CSP: the APPK page has no inline <script> / style=",
      " style=" not in appk and not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", appk))

# ---------------------------------------------------------------- 6. «Поддержать / Қолдау / Support»
css = open(os.path.join(_paths.WEB, "app.css"), encoding="utf-8").read()
nginx_headers = open(os.path.join(_paths.WEB, "..", "deploy", "nginx", "khalen-headers.conf"), encoding="utf-8").read()
sup =html[html.index('id="view-support"'):]
sup = sup[:sup.index("</section>")]
check("«Support» section: a view, a header tab and a footer link (KZ / RU / EN)",
      "'support'" in web.split("const VIEWS = ")[1].split("\n")[0] and 'href="#support" data-view="support"' in html
      and 'class="foot-support"' in html
      and all(f"'{k}': {{ kk: " in i18n for k in ("nav.support", "foot.support", "support.title", "support.lead",
                                                  "support.item1", "support.item2", "support.item3",
                                                  "support.item4a", "support.item4b", "support.btn",
                                                  "support.privacy", "support.legal"))
      and "Қолдау" in i18n and "'Support'" in i18n)
items = sup[sup.index('<ol class="support-list">'):sup.index("</ol>")]
check("«Support»: 5 items, the 4th (own compute node / LLM data center) links to Arnur with a plain <a href=\"/arnur\">, the 5th — the author",
      items.count("<li") == 5 and 'data-i18n="support.item5"' in items and '<a href="/arnur" data-route="arnur">Arnur</a>' in items
      and "google.com" not in sup and "LLM дата-центра" in sup and "LLM дата-орталығын" in i18n
      and "LLM data center" in i18n and not re.search(r"\son[a-z]+=", items))
check("«Support»: the one DonationAlerts link donationalerts.com/r/khalenk, new tab, noopener noreferrer",
      'href="https://www.donationalerts.com/r/khalenk" target="_blank" rel="noopener noreferrer"' in sup
      and len(re.findall(r"""href=["'][^"']*donationalerts""", html, re.I)) == 1)   # the domain is only named in the Policy text
check("«Support»: no third-party widget — no iframe / script / embed / object / form, no DonationAlerts in JS or CSS",
      not re.search(r"<(iframe|script|embed|object|form)\b", sup, re.I) and "donationalerts" not in web.lower()
      and "donationalerts" not in css.lower() and "<iframe" not in html.lower())
check("«Support» (v89): a gift to a private individual — the author — under art. 506 of the Civil Code (adilet), not a payment, and the CSP stays strict",
      "ст. 506 Гражданского кодекса" in sup and "физическому лицу — автору проекта Khalen K" in sup and "K990000409_" in sup
      and "506-бабына" in i18n and "Article 506 of the Civil Code" in i18n and "гражданской инициатив" not in sup and "донат (дарение)" in sup and "донаттар" in i18n and "пожертвовани" not in sup
      and 'data-i18n="support.legal"' in sup and " style=" not in html
      and not re.search(r"<script(?![^>]*\b(src|type=\"application/ld\+json\"))[^>]*>", html)
      and "script-src 'self'" in nginx_headers and "style-src 'self'" in nginx_headers
      and "donationalerts" not in nginx_headers.lower())
priv = html[html.index('id="doc-privacy"'):html.index('id="doc-terms"')]
terms = html[html.index('id="doc-terms"'):html.index('id="report-dlg"')]
check("Privacy Policy §8 (KZ / RU / EN): DonationAlerts — no widgets / trackers / scripts, nothing before a click",
      priv.count("donationalerts.com") == 3 and "нет виджетов, трекеров и скриптов DonationAlerts" in priv
      and "виджеттері, трекерлері мен скрипттері жоқ" in priv and "no DonationAlerts widgets, trackers or scripts" in priv)
check("Terms §1 (KZ / RU / EN): voluntary support under 42-VI, not a payment for services, no advantage",
      terms.count("DonationAlerts") == 3 and "не является оплатой услуг" in terms
      and "қызметтерге ақы төлеу болып табылмайды" in terms and "not a payment for services" in terms)
check("legal documents: the same edition v2.8-2026 (no new consent), the clarification date shown",
      app.CONSENT_VERSION == "v2.8-2026" and html.count("уточнения от 12.12.2026") == 2
      and html.count("clarified 12.12.2026") == 2 and html.count("нақтылаулар 12.12.2026") == 2)
check("Terms §3 / §4 / §6 and Privacy §3 (KZ / RU / EN): blocking an account without deleting it, appeal via t.me/khalen_kk",
      html.count("ограничить (заблокировать) доступ к аккаунту") == 1 and "қолжетімділікті шектеуге" in html
      and "may restrict (block) access to an account" in html
      and "может повлечь блокировку аккаунта" in html and "аккаунтты бұғаттауға әкелуі мүмкін" in html
      and "may lead to the account being blocked" in html
      and "удалить аккаунт заблокированного пользователя можно по его обращению" in html
      and "бұғатталған пайдаланушының аккаунтын" in html and "deleted on their request to the administration" in html
      and "журнал блокировок и разблокировок" in html and "бұғаттау мен бұғаттан шығару журналы" in html
      and "the log of blocks and unblocks" in html and html.count("t.me/khalen_kk") >= 9
      and "используется однократно в оперативной памяти, чтобы отправить на него уведомление о блокировке" in html
      and "жедел жадта бір рет қана" in html and "is used once, in memory only, to send it a notice of the block" in html)
check("Privacy §3 / §8 / §9 and Terms §4 (KZ / RU / EN): AI anti-spam of SOS and the Victory feed, human review",
      "обезличенные тексты SOS-объявлений" in html and "SOS-хабарландырулардың" in html
      and "anonymised texts of SOS alerts" in html
      and "Законом РК № 230-VIII" in html and "№ 230-VIII Заңына сәйкес" in html
      and "Under Law of the RK No. 230-VIII" in html
      and "автоматическим решением ИИ" in html and "ЖИ-дің автоматты шешімімен" in html and "automated AI decision" in html
      and "записи хранятся 90 дней" in html and "жазбалар 90 күн сақталады" in html and "entries are kept for 90 days" in html
      and "отклонённые истории удаляются через 30 дней" in html and "rejected stories are deleted after 30 days" in html)
check("contacts (footer, Privacy §1, Terms §1): halen06@mail.ru · Telegram t.me/khalen_kk; the channel stays in JSON-LD",
      html.count("· Telegram: <a href=\"https://t.me/khalen_kk\"") == 1 + 3 + 3
      and '"sameAs":["https://t.me/khalen_k"]' in html and html.count("t.me/khalen_k<") == 0)
check("Terms §3 / Privacy §3 (KZ / RU / EN): sign-in by the username or the confirmed e-mail (HMAC, not stored)",
      "Войти можно по логину или по e-mail" in html and "расталған e-mail арқылы кіруге болады" in html
      and "sign in with the username or with the e-mail confirmed" in html and "<b>вход по e-mail:</b>" in html
      and "<b>e-mail арқылы кіру:</b>" in html and "<b>signing in by e-mail:</b>" in html)
check("Terms §3 / Privacy §3 (KZ / RU / EN): password recovery by a one-time 15-minute link, no 6-digit code any more",
      "одноразовый 6-значный код, действующий 15 минут" not in html and "разового 6-значного кода" not in html
      and "6 санды код жібереді" not in html
      and "6-digit code valid" not in html and html.count("одноразовую ссылку для смены пароля") == 1
      and "бір реттік сілтеме жібереді" in html and "one-time password reset link" in html
      and "отметка о времени отправки" in html and "жіберу уақыты туралы белгі" in html and "a mark of when it was sent" in html)
check("«Support»: the warm accent lives in app.css only", ".nav-support" in css and ".support-btn" in css)

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all under-revision switch checks passed'}")
raise SystemExit(1 if fails else 0)
