"""SMAS claims «under revision» (settings.smas_disabled, default ON): an ordinary user is refused a claim to the
SMAS court (403 «smas_disabled», in the chosen language, before any AI call, nothing charged), the eOtinish
complaint and the first application keep working; the administrator still generates SMAS claims and toggles
the flag in ME (POST /api/admin/smas-mode). Real ASGI app, mocked Gemini, throw-away DB: python test_smas.py"""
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
MAILS, GEM = [], []


def mail_transport(request):
    MAILS.append(json.loads(request.content or b"{}"))
    return httpx.Response(200, json={"id": "m"})


mailer._transport = httpx.MockTransport(mail_transport)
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


APP = ("Прошу провести ремонт дороги по улице Абая и установить освещение во дворе. "
       "Прошу также разъяснить сроки вывоза мусора в нашем микрорайоне.")
RESP = ("Ваше обращение рассмотрено. Сообщаем, что ремонт дороги будет проведён при наличии финансирования. "
        "Разъясняем, что вопрос рассмотрен в пределах компетенции.")


def analyze(tok, target, lang="ru", stream=False):
    path = "/api/lawyer/analyze-stream" if stream else "/api/lawyer/analyze"
    return call("POST", path, {"application": APP, "response": RESP, "target_type": target}, tok,
                headers=[("accept-language", lang)])


def used(uid):
    with app.db() as c:
        return c.execute("SELECT daily_requests_used FROM users WHERE id = ?", (uid,)).fetchone()[0]


# ---------------------------------------------------------------- accounts
uU, tU = user("smas_user")
s, d = verify_email(tU, "smas-user@mail.kz")
check("ordinary user: contact confirmed (may use the analyzer)", s == 200 and d.get("contact_verified"), (s, d))
with app.db() as c:
    admin_id = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                         "created_at, is_admin) VALUES ('khalen','khalen',?,0,?,?,1)",
                         (app.bcrypt.hashpw(b"Admin-pass-123", app.bcrypt.gensalt(4)).decode(), app._today(),
                          app._iso(app._utcnow()))).lastrowid
app._init_db()
tA = app._issue_token(app.Response(), admin_id)
with app.db() as c:                       # the administrator has accepted the current documents too
    cols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
    if "consent_version" in cols:
        c.execute("UPDATE users SET consent_version = ? WHERE id = ?", (app.CONSENT_VERSION, admin_id))

# ---------------------------------------------------------------- 1. default: SMAS disabled for ordinary users
s, d = call("GET", "/api/status")
check("/api/status: smas_disabled = true by default", s == 200 and d.get("smas_disabled") is True, (s, d))
s, d = call("GET", "/api/lawyer/config")
check("/api/lawyer/config: smas_disabled = true by default", s == 200 and d.get("smas_disabled") is True, (s, d))

GEM.clear()
before = used(uU)
for lang in ("ru", "kk", "en"):
    s, d = analyze(tU, "smas", lang)
    check(f"user + SMAS claim ({lang}) -> 403 «smas_disabled» with the message in that language",
          s == 403 and d.get("code") == "smas_disabled" and d.get("detail") == MESSAGES["smas_disabled"][lang], (s, d))
s, d = analyze(tU, "smas", stream=True)
check("…the streamed analysis is refused the same way (plain JSON before the stream)",
      s == 403 and isinstance(d, dict) and d.get("code") == "smas_disabled", (s, d))
check("…refused BEFORE any AI call: Gemini not called, nothing charged", not GEM and used(uU) == before, (len(GEM), used(uU)))
with app.db() as c:
    n_docs = c.execute("SELECT COUNT(*) FROM user_legal_docs WHERE user_id = ?", (uU,)).fetchone()[0]
check("…and nothing stored in the archive", n_docs == 0, n_docs)

s, d = analyze(tU, "complaint")
check("user + eOtinish complaint still works (200, AI answer)", s == 200 and d.get("mode") == "ai" and d.get("target_type") == "complaint", (s, d))
s, d = analyze(tU, "application")
check("user + first application still works (200, AI answer)", s == 200 and d.get("mode") == "ai" and d.get("target_type") == "application", (s, d))
s, d = analyze(tU, "nonsense")
check("an unknown target falls back to the complaint (not a way around the gate)", s == 200 and d.get("target_type") == "complaint", (s, d))

# ---------------------------------------------------------------- 2. the administrator
s, d = analyze(tA, "smas")
check("administrator + SMAS claim -> 200, generated while disabled for everyone else",
      s == 200 and d.get("mode") == "ai" and d.get("target_type") == "smas", (s, d))

s, d = call("POST", "/api/admin/smas-mode", {"disabled": False}, tU)
check("ordinary user cannot toggle the flag -> 403", s == 403, (s, d))
s, d = call("POST", "/api/admin/smas-mode", {"disabled": False})
check("guest cannot toggle the flag -> 401", s == 401, (s, d))
check("…the flag is unchanged", app.smas_disabled() is True)

s, d = call("POST", "/api/admin/smas-mode", {"disabled": False}, tA)
check("administrator switches SMAS claims back on -> smas_disabled = false", s == 200 and d == {"smas_disabled": False}, (s, d))
check("…/api/status reflects it at once", call("GET", "/api/status")[1].get("smas_disabled") is False)
s, d = analyze(tU, "smas")
check("…now the ordinary user gets the SMAS claim (200)", s == 200 and d.get("target_type") == "smas", (s, d))

s, d = call("POST", "/api/admin/smas-mode", {"disabled": True}, tA)
check("administrator disables SMAS claims again", s == 200 and d == {"smas_disabled": True}, (s, d))
s, d = analyze(tU, "smas")
check("…ordinary user refused again (403)", s == 403 and d.get("code") == "smas_disabled", (s, d))
s, d = call("POST", "/api/admin/smas-mode", {"disabled": "maybe"}, tA)
check("invalid body -> 422, flag unchanged", s == 422 and app.smas_disabled() is True, (s, d))

# ---------------------------------------------------------------- 3. the Android manifest /kai/appk/version.json
vj = os.path.join(TMP, "version.json")
with open(vj, "w", encoding="utf-8") as f:
    json.dump({"versionCode": 10, "versionName": "1.0.9", "smasDisabled": True, "publicApiKey": "AQ.test"}, f)
app.APPK_VERSION_FILE = vj
s, d = call("GET", "/api/appk/version.json")
check("version.json via the backend: static fields kept + live smasDisabled (true)",
      s == 200 and d.get("versionCode") == 10 and d.get("publicApiKey") == "AQ.test" and d.get("smasDisabled") is True, (s, d))
call("POST", "/api/admin/smas-mode", {"disabled": False}, tA)
s, d = call("GET", "/api/appk/version.json")
check("…ME switch off -> the app reads smasDisabled = false (no new APK needed)", s == 200 and d.get("smasDisabled") is False, (s, d))
call("POST", "/api/admin/smas-mode", {"disabled": True}, tA)
check("…and true again", call("GET", "/api/appk/version.json")[1].get("smasDisabled") is True)
app.set_sleep(True)
s, d = call("GET", "/api/appk/version.json")
check("…answers in sleep mode too (update checks keep working)", s == 200 and d.get("smasDisabled") is True, (s, d))
app.set_sleep(False)
app.APPK_VERSION_FILE = os.path.join(TMP, "missing.json")
check("…missing static file -> 404 (nginx then serves nothing else)", call("GET", "/api/appk/version.json")[0] == 404)
conf = open(os.path.join(_paths.NGINX, "khalen-app.conf"), encoding="utf-8").read()
check("nginx: /kai/appk/version.json -> backend, static fallback on 502/503/504",
      "location = /kai/appk/version.json" in conf and "/api/appk/version.json" in conf and "@appk_version_static" in conf)

# ---------------------------------------------------------------- 3. the page
web = open(os.path.join(_paths.WEB, "app.js"), encoding="utf-8").read()
html = open(os.path.join(_paths.WEB, "index.html"), encoding="utf-8").read()
i18n = open(os.path.join(_paths.WEB, "i18n.js"), encoding="utf-8").read()
check("page: SMAS option disabled + labelled for non-admins, switch in ME posts admin/smas-mode",
      "function applySmas()" in web and "opt.disabled = blocked" in web and "postJson('admin/smas-mode'" in web
      and 'id="smas-toggle"' in html and 'id="smas-note"' in html)
check("i18n: SMAS strings in KZ / RU / EN",
      all(f"'smas.{k}': {{ kk: " in i18n and f"'smas.{k}'" in i18n for k in ("title", "badge", "unavailable", "on", "off"))
      and all(all(lg in MESSAGES["smas_disabled"] for lg in ("kk", "ru", "en")) for _ in [0]))

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all SMAS switch checks passed'}")
raise SystemExit(1 if fails else 0)
