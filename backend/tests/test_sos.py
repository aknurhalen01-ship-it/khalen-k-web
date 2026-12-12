"""SOS: Paws — GeoIP, Resend gateway (mocked), rate limit, subscribe / verify / unsubscribe, alerts,
admin volunteers. Runs the real ASGI app (all middleware) on a throw-away DB: python test_sos.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import hashlib  # noqa: E402
from messages import MESSAGES  # noqa: E402
import asyncio
import contextlib
import io
import json
import os
import re
import tempfile
import urllib.parse

os.environ.update({"KHALEN_DB": os.path.join(tempfile.mkdtemp(), "t.db"), "JWT_SECRET": "x" * 48,
                   "ANALYTICS_SALT": "a" * 64, "GEOIP_PATH": "/nonexistent.mmdb"})
import httpx  # noqa: E402

import app  # noqa: E402
import mailer  # noqa: E402
from regions import REGIONS, region_from_record  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


# ---------------------------------------------------------------- Resend mock
SENT = []           # every request the mailer makes


def resend_handler(request: httpx.Request) -> httpx.Response:
    SENT.append({"url": str(request.url), "auth": request.headers.get("authorization"),
                 "json": json.loads(request.content)})
    return httpx.Response(200, json={"id": f"msg_{len(SENT)}"})


mailer._transport = httpx.MockTransport(resend_handler)
mailer.RESEND_API_KEY = "re_test_key"


async def _call(method, path, body=None, cookie=None, ip=None, lang="ru"):
    raw = json.dumps(body).encode() if body is not None else b""
    p, _, q = path.partition("?")
    headers = [(b"host", b"test"), (b"x-lang", lang.encode()), (b"content-type", b"application/json")]
    if cookie:
        headers.append((b"cookie", f"khalen_token={cookie}".encode()))
    if ip:
        headers.append((b"x-real-ip", ip.encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": p, "raw_path": p.encode(), "query_string": q.encode(), "root_path": "", "headers": headers,
             "client": ("127.0.0.1", 50000), "server": ("test", 80)}
    sent = {"body": b""}
    done = False

    async def receive():
        nonlocal done
        if done:
            await asyncio.sleep(3600)
        done = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            sent["status"] = msg["status"]
            sent["headers"] = {k.decode(): v.decode() for k, v in msg["headers"]}
        elif msg["type"] == "http.response.body":
            sent["body"] += msg.get("body", b"")

    await app.app(scope, receive, send)
    try:
        data = json.loads(sent["body"]) if sent["body"] else None
    except ValueError:
        data = None
    return sent["status"], data, sent.get("headers", {})


def call(*a, **kw):
    return asyncio.run(_call(*a, **kw))


def token_for(uid):
    return app._issue_token(app.Response(), uid)


def user(name, verified=True):
    """verified: a confirmed e-mail (an HMAC hash only) — v89: an SOS alert needs a confirmed contact."""
    with app.db() as c:                   # sign-up flow itself: test_register.py
        app.create_account(c, name, app.bcrypt.hashpw(b"Str0ng-pass", app.bcrypt.gensalt(4)).decode())
    with app.db() as c:
        uid = c.execute("SELECT id FROM users WHERE username_lc = ?", (name.lower(),)).fetchone()["id"]
        if verified:
            c.execute("UPDATE users SET contact_verified = 1, verified_channel = 'email', verified_hash = ? WHERE id = ?",
                      (hashlib.sha256(name.lower().encode()).hexdigest(), uid))
    return uid


# ---------------------------------------------------------------- 1. GeoIP mapping (no IP involved)
kz = lambda city, sub="": {"country": {"iso_code": "KZ"}, "city": {"names": {"en": city}},  # noqa: E731
                           "subdivisions": [{"names": {"en": sub}}] if sub else []}
cases = [(kz("Almaty", "Almaty"), "ala"), (kz("Talgar", "Almaty Oblysy"), "alm"), (kz("Astana"), "ast"),
         (kz("Nur-Sultan"), "ast"), (kz("Semey", "East Kazakhstan"), "abai"), (kz("Oskemen", "East Kazakhstan"), "vko"),
         (kz("Karaganda", "Qaraghandy Oblysy"), "kar"), (kz("Unknownville", "Mangghystau Oblysy"), "man"),
         (kz("Shymkent"), "shy"), (kz("Kentau", "Turkistan Region"), "tur"), (kz("Zhezkazgan", "Ulytau"), "ult"),
         (kz("Village", "North Kazakhstan"), "sko"),
         ({"country": {"iso_code": "RU"}, "city": {"names": {"en": "Moscow"}}}, None), (None, None), ({}, None)]
for rec, want in cases:
    check(f"geo map {(rec or {}).get('city', {}).get('names', {}).get('en')!r} -> {want}", region_from_record(rec) == want)
check("20 regions of Kazakhstan, 3 languages each", len(REGIONS) == 20 and all(len(v) == 3 for v in REGIONS.values()))


class FakeReader:          # stands in for the DB-IP .mmdb reader
    def __init__(self):
        self.seen = []

    def get(self, ip):
        self.seen.append(ip)
        return kz("Pavlodar", "Pavlodar Region") if ip == "203.0.113.5" else None


fake = FakeReader()
app._geo_reader, app._geo_checked = fake, True
out = io.StringIO()
with contextlib.redirect_stdout(out):
    s, d, _ = call("GET", "/api/geo/detect", ip="203.0.113.5")
check("geo/detect returns the region only", s == 200 and d == {"region": "pav", "available": True}, (s, d))
check("geo/detect never prints the IP", "203.0.113.5" not in out.getvalue())
s, d, _ = call("GET", "/api/geo/detect")
check("geo/detect without an IP -> region null", d == {"region": None, "available": True}, d)
app._geo_reader, app._geo_checked = None, True
s, d, _ = call("GET", "/api/geo/detect", ip="203.0.113.5")
check("geo/detect without the database -> available false", d == {"region": None, "available": False}, d)
with app.db() as c:
    dump = "\n".join(str(tuple(r)) for t in ("users", "sos_alerts", "sos_volunteers", "mail_events", "analytics_uniques")
                     for r in c.execute(f"SELECT * FROM {t}"))
check("the IP is stored nowhere in the database", "203.0.113.5" not in dump)

# ---------------------------------------------------------------- 2. Resend gateway
SENT.clear()
res = asyncio.run(mailer.send_email("someone@example.org", "S", "t", "https://khalen-k.com/api/sos/unsubscribe?token=T"))
req = SENT[-1]
check("Resend: POST https://api.resend.com/emails", req["url"] == "https://api.resend.com/emails")
check("Resend: Authorization: Bearer <key>", req["auth"] == "Bearer re_test_key")
check("Resend: from / to / subject / text — plain text only, no HTML part", req["json"]["from"] == mailer.RESEND_FROM
      and req["json"]["to"] == ["someone@example.org"] and req["json"]["subject"] == "S" and req["json"]["text"] == "t"
      and "html" not in req["json"], req["json"].keys())
check("Resend: List-Unsubscribe + one-click headers", req["json"]["headers"]["List-Unsubscribe"].startswith("<https://khalen-k.com/api/sos/unsubscribe")
      and req["json"]["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click")
check("Resend: returns ok + message id", res == {"ok": True, "status": 200, "id": "msg_1"}, res)
out = io.StringIO()
with contextlib.redirect_stdout(out):
    asyncio.run(mailer.send_email("secret.person@example.org", "Private subject", "private body"))
log = out.getvalue()
check("Zero-Log: no address / subject / text in the log", "secret.person" not in log and "Private" not in log
      and "private body" not in log and "status=200" in log and "id=msg_" in log, log)
key = mailer.RESEND_API_KEY
mailer.RESEND_API_KEY = ""
n_before = len(SENT)
check("no API key -> nothing is sent, no exception",
      asyncio.run(mailer.send_email("a@b.kz", "s", "t"))["ok"] is False and len(SENT) == n_before)
mailer.RESEND_API_KEY = key
subj, text, page = mailer.sos_email({"id": 7, "category": "lost", "landmark": "Рынок\nSubject: x", "description": "<script>x</script>",
                                     "contact_info": "@cat"}, REGIONS["ala"], "https://u", attached=2)
check("SOS HTML: the simplest page — white, system font 15px #111, max 560px, <hr> between ҚАЗ / РУС / ENG",
      "background:#ffffff" in page and "font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif" in page
      and "font-size: 15px" in page and "color: #111" in page and "max-width: 560px" in page
      and page.count("<hr") >= 3 and all(f"<b>{t}</b>" in page for t in ("ҚАЗ", "РУС", "ENG")), page[:300])
check("SOS HTML: region, category, landmark, description, contact in each language",
      all(x in page for x in (f"Регион: {REGIONS['ala'][1]}", f"Өңір: {REGIONS['ala'][0]}", f"Region: {REGIONS['ala'][2]}",
                              "Категория: Потерялся", "Санат: Жоғалды", "Category: Lost", "Ориентир: Рынок Subject: x",
                              "Landmark: Рынок", "Контакт для связи: @cat")), page[:600])
check("SOS HTML: inline photos cid:sos1 / cid:sos2 with the requested style, no remote images",
      '<img src="cid:sos1"' in page and '<img src="cid:sos2"' in page
      and "max-width:100%; height:auto; border-radius:6px; margin-top:8px;" in page
      and not re.search(r'<img[^>]+src="https?:', page), "")
check("SOS HTML: no marketing (no tables, gradients, shadows, button styles, background colours), user text escaped",
      not any(x in page for x in ("<table", "gradient", "box-shadow", "padding:11px", "background:#4f46e5", "<script>x"))
      and "&lt;script&gt;" in page, "")
check("SOS HTML: plain links to the card and one-click unsubscribe",
      'href="https://khalen-k.com/#sos/signal/7"' in page and 'href="https://u"' in page, "")
check("SOS e-mail: calm plain subject (no emoji / banners)", subj == f"SOS: Потерялся — {REGIONS['ala'][1]}", subj)
check("SOS e-mail is trilingual plain text with the card link on its own line",
      all(w in text for w in ("Жоғалды", "Потерялся", "Lost")) and "\nhttps://khalen-k.com/#sos/signal/7\n" in text
      and "<br>" not in text and "<hr" not in text and "<img" not in text)   # user text stays verbatim in text/plain
check("user text cannot add lines of its own (newlines collapsed)", "Ориентир: Рынок Subject: x" in text
      and "\nSubject: x" not in text, text[:200])
check("SOS e-mail: ҚАЗ / РУС / ENG blocks, no «photos attached» line without photos",
      all(x in text for x in ("ҚАЗ · Шұғыл SOS-сигнал: Жоғалды", "РУС · Срочный SOS-сигнал: Потерялся", "ENG · Urgent SOS alert: Lost",
                              "Бағдар: Рынок", "Landmark: Рынок", "Контакт: @cat"))
      and "во вложении" not in mailer.sos_email({"category": "lost"}, REGIONS["ala"], "https://u")[1]
      and '<img' not in mailer.sos_email({"category": "lost"}, REGIONS["ala"], "https://u")[2], text[:300])
for name, (s_, t_) in {"code": mailer.code_email("123456"), "verify": mailer.verify_email(("a", "b", "c"), "https://v", "https://u"),
                       "test": mailer.test_email()}.items():
    check(f"{name} e-mail: plain text, no tags / emoji banners", not re.search(r"<[a-zA-Z/][^>]*>", t_) and "🐾" not in s_ + t_, t_[:80])

# rate limit: 3 per address / per IP in 10 minutes
check("rate limit: 1st-3rd allowed", all(app.mail_allowed("rl@example.org") for _ in range(3)))
check("rate limit: 4th to the same address refused", not app.mail_allowed("rl@example.org"))
check("rate limit: other address, same IP: 3 then refused",
      [app.mail_allowed(f"x{i}@example.org", "198.51.100.7") for i in range(4)] == [True, True, True, False])
with app.db() as c:
    evs = [r[0] for r in c.execute("SELECT key_hash FROM mail_events")]
check("rate-limit table keeps only hashes", evs and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in evs)
      and not any("example" in h for h in evs))

# ---------------------------------------------------------------- 3. subscribe / verify / unsubscribe
with app.db() as c:
    c.execute("DELETE FROM mail_events")
SENT.clear()
s, d, _ = call("POST", "/api/sos/subscribe", {"region": "ala", "email": "Vol@Example.org", "consent": False})
check("subscribe without consent -> 400", s == 400, (s, d))
s, d, _ = call("POST", "/api/sos/subscribe", {"region": "xx", "email": "vol@example.org", "consent": True})
check("subscribe to an unknown region -> 400", s == 400, (s, d))
s, d, _ = call("POST", "/api/sos/subscribe", {"region": "ala", "email": "not-an-email", "consent": True})
check("subscribe with a bad e-mail -> 400", s == 400, (s, d))
s, d, _ = call("POST", "/api/sos/subscribe", {"region": "ala", "email": "Vol@Example.org", "consent": True}, ip="198.51.100.20")
check("subscribe -> 202", s == 202, (s, d))
mail = SENT[-1]["json"]
verify = re.search(r"https://khalen-k\.com/api/sos/verify\?token=([\w\-]+)", mail["text"]).group(1)
unsub = re.search(r"/api/sos/unsubscribe\?token=([\w\-]+)", mail["text"]).group(1)
check("verification e-mail: to the normalised address, trilingual, with unsubscribe link",
      mail["to"] == ["vol@example.org"] and "Подтвердите" in mail["text"] and "Confirm" in mail["text"] and unsub)
with app.db() as c:
    row = c.execute("SELECT * FROM sos_volunteers WHERE destination = 'vol@example.org'").fetchone()
check("pending subscription stored unverified", row and row["is_verified"] == 0)
s, d, h = call("GET", "/api/sos/verify?token=wrong")
check("verify with a wrong token -> redirect ?sos=invalid", s == 303 and "sos=invalid" in h["location"], (s, h))
s, d, h = call("GET", f"/api/sos/verify?token={verify}")
check("verify -> redirect ?sos=verified", s == 303 and "sos=verified" in h["location"], (s, h))
with app.db() as c:
    row = c.execute("SELECT * FROM sos_volunteers WHERE destination = 'vol@example.org'").fetchone()
check("subscription is verified and the token is spent", row["is_verified"] == 1 and row["verify_token"] is None)
n = len(SENT)
s, d, _ = call("POST", "/api/sos/subscribe", {"region": "ala", "email": "vol@example.org", "consent": True}, ip="198.51.100.20")
check("subscribing again: same answer, no new e-mail (no probing)", s == 202 and len(SENT) == n, (s, d))
for i in range(2):
    call("POST", "/api/sos/subscribe", {"region": "ast", "email": f"spam{i}@example.org", "consent": True}, ip="198.51.100.20")
s, d, _ = call("POST", "/api/sos/subscribe", {"region": "ast", "email": "spam9@example.org", "consent": True}, ip="198.51.100.20")
check("4th verification e-mail from one IP in 10 min -> 429", s == 429, (s, d))

# ---------------------------------------------------------------- 4. alerts + broadcast
author, other, admin_id = user("author1"), user("other1"), None
with app.db() as c:
    admin_id = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                         "created_at, is_admin) VALUES ('khalen','khalen','!',0,?,?,1)",
                         (app._today(), app._now_iso())).lastrowid
    c.execute("DELETE FROM mail_events")
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at) "
              "VALUES ('ala','email','pending@example.org','self',0,'u-pend',?), "
              "('ast','email','astana@example.org','self',1,'u-ast',?), "
              "('ala','email','shelter@example.org','admin',1,'u-shelter',?)", (app._now_iso(),) * 3)
t_author, t_other, t_admin = token_for(author), token_for(other), token_for(admin_id)

# AI anti-spam (v78): this suite does not test the moderation — every check answers «ok»
import gemini as _gm  # noqa: E402


async def _mod_ok(*_a, **_k):
    return {"verdict": "ok", "category": "none", "confidence": 0.99, "reason": "ok", "model": "mock"}


_gm.moderate = _mod_ok
alert = {"region": "ala", "category": "injured", "landmark": "Парк 28 панфиловцев, у входа",
         "description": "Раненая собака, хромает. Сообщила Ахметова Айгерим Серікқызы.", "contact_info": "+7 701 000 00 00",
         "consent": True}
s, d, _ = call("POST", "/api/sos", alert)
check("guest cannot post an alert -> 401", s == 401, (s, d))
nocontact = user("nocontact1", verified=False)
s, d, _ = call("POST", "/api/sos", alert, token_for(nocontact))
with app.db() as c:
    n_nc = c.execute("SELECT COUNT(*) FROM sos_alerts WHERE user_id = ?", (nocontact,)).fetchone()[0]
check("v89: signed in WITHOUT a confirmed e-mail / Telegram -> 403 contact_required (confirm it in the profile), nothing stored",
      s == 403 and d.get("code") == "contact_required" and d["detail"] == app.tr("sos_contact_required") and n_nc == 0, (s, d))
check("v89: the contact_required text in KZ / RU / EN names e-mail and Telegram",
      all("Telegram" in MESSAGES["sos_contact_required"][l] and "e-mail" in MESSAGES["sos_contact_required"][l]
          for l in ("kk", "ru", "en")))
s, d, _ = call("POST", "/api/sos", {**alert, "consent": False}, t_author)
check("alert without consent -> 400", s == 400, (s, d))
s, d, _ = call("POST", "/api/sos", {**alert, "contact_info": "call me maybe"}, t_author)
check("alert with an invalid contact -> 400", s == 400, (s, d))
SENT.clear()
out = io.StringIO()
with contextlib.redirect_stdout(out):
    s, d, _ = call("POST", "/api/sos", alert, t_author)
check("author posts an alert -> 202, the AI check runs in the background", s == 202 and d["status"] == "pending", (s, d))
first_id = d["id"]
s, d, _ = call("GET", f"/api/sos/alert/{first_id}", None, t_author)
check("…and the alert is published (moderation ok)", s == 200 and d["status"] == "active" and d["moderation"] == "ok", (s, d))
check("names in the description are removed by the server shredder",
      "Ахметова" not in d["description"] and "[ФИО_СКРЫТО]" in d["description"], d.get("description"))
to = sorted(x["json"]["to"][0] for x in SENT)
check("broadcast: only verified volunteers of the alert's region", to == ["shelter@example.org", "vol@example.org"], to)
check("broadcast e-mail carries the volunteer's own unsubscribe link",
      any("u-shelter" in x["json"]["headers"]["List-Unsubscribe"] for x in SENT))
check("broadcast log: counts only", "sos-broadcast: email=2" in out.getvalue()
      and "example.org" not in out.getvalue() and "Раненая" not in out.getvalue(), out.getvalue())
check("daily limit is 5 SOS alerts per account", app.SOS_PER_DAY == 5, app.SOS_PER_DAY)
codes = [call("POST", "/api/sos", {**alert, "region": "ast", "description": ["Рыжий кот на дереве, не может спуститься", "Щенок в канаве у дороги, скулит", "Голубь с перебитым крылом во дворе", "Ёжик застрял в заборе у школы"][i]},
              t_author)[0] for i in range(4)]   # alerts 2–5 (different texts: the same text twice is flood)
check("alerts 2–5 within 24 h are allowed (5 per day)", codes == [202] * 4, codes)
s, d, _ = call("POST", "/api/sos", alert, t_author)
check("6th alert within 24 h -> 429 with «no more than 5» (kk / ru / en)", s == 429 and d["detail"] == app.tr("sos_limit", n=5)
      and "5" in d["detail"], (s, d))
check("v89: the limit text says «today», «5 per day» and the direct contact t.me/khalen_kk (kk / ru / en)",
      all("t.me/khalen_kk" in MESSAGES["sos_limit"][l] and "{n}" in MESSAGES["sos_limit"][l] for l in ("kk", "ru", "en"))
      and "Лимит SOS-сигналов на сегодня исчерпан (не более 5 в сутки)" in MESSAGES["sos_limit"]["ru"].format(n=5))
with app.db() as c:
    n6 = c.execute("SELECT COUNT(*) FROM sos_alerts WHERE user_id = (SELECT user_id FROM sos_alerts WHERE id = ?)", (first_id,)).fetchone()[0]
check("…the 6th alert was not stored", n6 == 5, n6)

s, d, _ = call("GET", "/api/sos?region=ala")
check("guest sees the alert but not the contact", s == 200 and d and d[0]["contact_info"] is None and d[0]["contact_hidden"], d)
s, d, _ = call("GET", "/api/sos?region=ala", cookie=t_other)
check("signed-in user sees the contact, but only registry volunteers may close it", d[0]["contact_info"] == "+7 701 000 00 00"
      and d[0]["can_report"] is False, d)
s, d, _ = call("GET", "/api/sos?region=ast")
check("region filter works", len(d) == 4 and all(a["region"] == "ast" for a in d), d)   # alerts 2–5 above
check("guest cannot close an alert", not d[0]["can_report"], d)
s, d, _ = call("POST", f"/api/sos/{first_id}/resolve", cookie=t_author)
check("one-click «help given» is gone -> 410", s == 410, (s, d))
s, d, _ = call("GET", "/api/sos?region=ala", cookie=t_other)
check("…and the alert stays active with its contact", d[0]["status"] == "active" and d[0]["contact_info"], d)

# no time limit any more: an alert older than 7 days stays in the feed and survives the cleanup
OLD = "2000-01-01T00:00:00+00:00"
with app.db() as c:
    c.execute("UPDATE sos_alerts SET created_at = ?, expires_at = ? WHERE id = ?", (OLD, OLD, first_id))
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, verify_token, unsubscribe_token, created_at) "
              "VALUES ('kar','email','old@example.org','self',0,'v-old','u-old','2000-01-01T00:00:00+00:00')")
res = app.sos_cleanup()
with app.db() as c:
    kept = c.execute("SELECT contact_info FROM sos_alerts WHERE id = ?", (first_id,)).fetchone()
    old = c.execute("SELECT COUNT(*) FROM sos_volunteers WHERE destination = 'old@example.org'").fetchone()[0]
check("cleanup does NOT delete an active alert older than 7 days (contact kept while active)",
      kept is not None and kept[0] == "+7 701 000 00 00" and "alerts" not in res, (kept, res))
s, d, _ = call("GET", "/api/sos?region=ala", cookie=t_other)
check("…and it is still in the active feed with its contact", any(a["id"] == first_id and a["contact_info"] for a in d), d)
check("no «expires» field is sent to the client any more", d and "expires_at" not in d[0], d and d[0].keys())
check("cleanup still deletes unconfirmed subscriptions after 48 h", old == 0)
html = mailer.sos_email({"category": "lost", "landmark": "x", "description": "y", "contact_info": "@z"}, ("a", "b", "c"), "https://u")
check("e-mail footer: «kept until help is provided», no «7 days» any more",
      "Объявление хранится до оказания помощи; после закрытия фото-отчётом личный контакт стирается" in html[1]
      and "көмек көрсетілгенге дейін сақталады" in html[1] and "personal contact details are erased" in html[1]
      and "7 дней" not in html[1] and "7 days" not in html[1] and "7 күн" not in html[1], html[1][-600:])

# no API key: the alert is still published, nothing is sent
mailer.RESEND_API_KEY = ""
SENT.clear()
other2 = user("other2")
s, d, _ = call("POST", "/api/sos", {**alert, "region": "ala"}, token_for(other2))
check("no Resend key: alert published without errors", s == 202 and not SENT
      and call("GET", f"/api/sos/alert/{d['id']}", None, token_for(other2))[1]["status"] == "active", (s, d))
mailer.RESEND_API_KEY = key

# unsubscribe (GET link and RFC 8058 one-click POST) — works even in sleep mode
s, d, h = call("GET", f"/api/sos/unsubscribe?token={unsub}")
with app.db() as c:
    left = c.execute("SELECT COUNT(*) FROM sos_volunteers WHERE destination = 'vol@example.org'").fetchone()[0]
check("unsubscribe link removes the address completely", s == 303 and "sos=unsubscribed" in h["location"] and left == 0, (s, h))
app.set_sleep(True)
s, d, _ = call("POST", "/api/sos/unsubscribe?token=u-ast")
s2, d2, _ = call("GET", "/api/sos?region=ala")
app.set_sleep(False)
check("one-click unsubscribe works even in sleep mode", s == 200 and d == {"unsubscribed": True}, (s, d))
check("the SOS feed works 24/7 — even in sleep mode", s2 == 200, (s2, d2))

# ---------------------------------------------------------------- 5. admin: volunteers & shelters, test e-mail
for path, method, body in [("/api/admin/sos/volunteers", "GET", None),
                           ("/api/admin/sos/volunteers", "POST", {"region": "pav", "destination": "x@shelter.kz"}),
                           ("/api/admin/sos/test-email", "POST", {"to": "x@y.kz"})]:
    s, d, _ = call(method, path, body, t_other)
    check(f"{method} {path}: 403 for a normal user", s == 403, (s, d))
s, d, _ = call("POST", "/api/admin/sos/volunteers", {"region": "pav", "destination": "Help@Shelter.kz", "label": "Приют «Лапа»"}, t_admin)
check("admin adds a shelter: an invitation is sent, the entry waits for «I'm in»", s == 201 and d["pending"] is True, (s, d))
s, d, _ = call("POST", "/api/admin/sos/volunteers", {"region": "pav", "destination": "help@shelter.kz"}, t_admin)
check("duplicate shelter -> 409", s == 409, (s, d))
s, d, _ = call("GET", "/api/admin/sos/volunteers", None, t_admin)
pav = next(x for x in d["stats"] if x["region"] == "pav")
shelter = next(x for x in d["items"] if x["destination"] == "help@shelter.kz")
check("admin list: stats per region + shelter shown in full (invited, not yet confirmed)",
      pav["shelters"] == 1 and shelter["is_verified"] is False, d)
check("admin list: self-subscribed volunteers are masked",
      all("***@" in x["destination"] for x in d["items"] if x["source"] == "self" and x["channel"] == "email"), d["items"])
s, d, _ = call("DELETE", f"/api/admin/sos/volunteers/{shelter['id']}", None, t_admin)
check("admin deletes a record", s == 200, (s, d))
SENT.clear()
s, d, _ = call("POST", "/api/admin/sos/test-email", {"to": "owner@example.org"}, t_admin)
check("admin test e-mail goes through Resend", s == 200 and d["ok"] and d["id"] and SENT[-1]["json"]["to"] == ["owner@example.org"], (s, d))
check("…from the single sender admin@khalen-k.com", SENT[-1]["json"]["from"] == "Khalen K <admin@khalen-k.com>", SENT[-1]["json"]["from"])

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all SOS checks passed'}")
raise SystemExit(1 if fails else 0)
