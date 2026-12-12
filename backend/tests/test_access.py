"""Access control end to end: contact verification (e-mail code / Telegram link, HMAC only), the
compliance gate (consent_required), the AI Response Analyzer lock, SOS 24/7 during sleep mode, and closing SOS
alerts ONLY by registry volunteers / shelters. Real ASGI app, throw-away DB, Resend + Telegram mocked:
python test_access.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import hashlib  # noqa: E402
import asyncio
import base64
import io
import json
import os
import re
import tempfile

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"),
                   "GEOIP_PATH": "/nonexistent.mmdb", "TELEGRAM_BOT_TOKEN": "123456:TEST-TOKEN",
                   "TELEGRAM_BOT_USERNAME": "khalen_sos_test_bot", "TELEGRAM_WEBHOOK_SECRET": "hook-secret"})
import httpx  # noqa: E402
from PIL import Image  # noqa: E402

import app  # noqa: E402
import mailer  # noqa: E402
from messages import MESSAGES  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []
MAILS, TG = [], []


def transport(request):
    body = json.loads(request.content or b"{}")
    if request.url.host == "api.resend.com":
        MAILS.append(body)
        return httpx.Response(200, json={"id": f"m{len(MAILS)}"})
    TG.append((request.url.path.rsplit("/", 1)[-1], body))
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})


mailer._transport = httpx.MockTransport(transport)
mailer.RESEND_API_KEY = "re_test"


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


PW_HASH = __import__("bcrypt").hashpw(b"Str0ng-pass", __import__("bcrypt").gensalt(4)).decode()


def user(name):
    """A plain account WITHOUT a confirmed contact (as accounts created before v2.3 / via Google) —
    the sign-up flow itself is tested in test_register.py."""
    with app.db() as c:
        uid = app.create_account(c, name, PW_HASH)
    return uid, app._issue_token(app.Response(), uid)


def ru(key, **kw):
    return MESSAGES[key]["ru"].format(**kw)


def jpeg():
    b = io.BytesIO(); Image.new("RGB", (80, 60), (20, 160, 90)).save(b, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


def last_code():
    return re.search(r"Khalen K: (\d{6})", MAILS[-1]["text"]).group(1)


def verify_email(tok, email):
    s, d = call("POST", "/api/me/verify/email", {"email": email}, tok)
    assert s == 200, (s, d)
    s, d = call("POST", "/api/me/verify/email/confirm", {"code": last_code()}, tok)
    assert s == 200, (s, d)
    return d


ALERT = {"region": "ala", "category": "injured", "landmark": "Остановка у рынка", "description": "Собака хромает, нужна помощь",
         "contact_info": "+7 701 555 44 33", "consent": True}
REPORT = {"text": "Отвезли в клинику, всё хорошо", "photos": [jpeg()]}
HOOK = [("x-telegram-bot-api-secret-token", "hook-secret")]

# AI anti-spam (v78): this suite does not test the moderation — every check answers «ok»
import gemini as _gm  # noqa: E402


async def _mod_ok(*_a, **_k):
    return {"verdict": "ok", "category": "none", "confidence": 0.99, "reason": "ok", "model": "mock"}


_gm.moderate = _mod_ok

with app.db() as c:
    admin_id = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                         "created_at, is_admin) VALUES ('khalen','khalen','!',0,?,?,1)", (app._today(), app._now_iso())).lastrowid
app._init_db()                                         # the start-up migration marks khalen as verified
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
t_admin = app._issue_token(app.Response(), admin_id)

# ---------------------------------------------------------------- 1. AI Response Analyzer lock (3 conditions)
s, d = call("POST", "/api/lawyer/run")
check("AI Response Analyzer: guest -> 401", s == 401, (s, d))
uid, tok = user("lawyer_user")
with app.db() as c:
    c.execute("UPDATE users SET consent_version = 'v0-old' WHERE id = ?", (uid,))
s, d = call("POST", "/api/lawyer/run", None, tok)
check("AI Response Analyzer: old consent -> 403 consent_required", s == 403 and d.get("code") == "consent_required"
      and d["detail"] == ru("consent_gate"), (s, d))
s, me = call("GET", "/api/me", None, tok)
check("/api/me: consent_current false, lawyer_allowed false", me["consent_current"] is False and me["lawyer_allowed"] is False, me)
call("POST", "/api/consent", {"consent": True}, tok)
s, d = call("POST", "/api/lawyer/run", None, tok)
check("AI Response Analyzer: consent ok but no confirmed contact -> 403 verification_required",
      s == 403 and d.get("code") == "verification_required" and d["detail"] == ru("verify_needed"), (s, d))
s, me = call("GET", "/api/me", None, tok)
check("/api/me: contact_verified false", me["contact_verified"] is False and me["lawyer_allowed"] is False, me)

# ---------------------------------------------------------------- 2. e-mail verification (HMAC only)
EMAIL = "Volunteer.Ann@Example.org"
MAILS.clear()
s, d = call("POST", "/api/me/verify/email", {"email": EMAIL}, tok)
check("verify e-mail: code sent via Resend", s == 200 and d["sent"] and MAILS and MAILS[-1]["to"] == ["volunteer.ann@example.org"], (s, d))
code = last_code()
check("code e-mail: 6 digits, trilingual", re.fullmatch(r"\d{6}", code) and "html" not in MAILS[-1]
      and all(x in MAILS[-1]["text"] for x in ("код подтверждения", "растау коды", "confirmation code")), code)
with app.db() as c:
    row = dict(c.execute("SELECT * FROM contact_codes WHERE user_id = ?", (uid,)).fetchone())
check("contact_codes keeps only hashes (no e-mail, no code) and a 15-min TTL",
      "example.org" not in json.dumps(row).lower() and code not in json.dumps(row)
      and re.fullmatch(r"[0-9a-f]{64}", row["contact_hash"]) and re.fullmatch(r"[0-9a-f]{64}", row["secret_hash"]), row)
s, d = call("POST", "/api/me/verify/email/confirm", {"code": "000000" if code != "000000" else "111111"}, tok)
check("wrong code -> 400", s == 400 and d["detail"] == ru("verify_wrong"), (s, d))
s, d = call("POST", "/api/me/verify/email/confirm", {"code": code}, tok)
check("right code -> verified (channel email)", s == 200 and d["contact_verified"] and d["verified_channel"] == "email", (s, d))
s, d = call("POST", "/api/me/verify/email/confirm", {"code": code}, tok)
check("a code works only once", s == 400 and d["detail"] == ru("verify_expired"), (s, d))
s, d = call("POST", "/api/lawyer/run", None, tok)
# v2.6+: /api/lawyer/run is the access check only — the daily limit is charged by /api/lawyer/analyze(-stream),
# and only for an answer the AI actually gave
check("AI Response Analyzer: all 3 conditions met -> 200, nothing charged by the access check", s == 200 and d["allowed"] and d["daily_requests_used"] == 0, (s, d))
with app.db() as c:
    urow = dict(c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())
check("users: verified_hash = HMAC-SHA256(salt, email:normalised) — no e-mail in the row",
      urow["verified_hash"] == app.contact_hash("email", "volunteer.ann@example.org")
      and "example.org" not in json.dumps(urow).lower() and urow["contact_verified"] == 1, urow)

# brute force + rate limit
uid2, tok2 = user("brute_user")
call("POST", "/api/me/verify/email", {"email": "brute@example.org"}, tok2)
for _ in range(app.CODE_TRIES):
    call("POST", "/api/me/verify/email/confirm", {"code": "999999" if last_code() != "999999" else "888888"}, tok2)
s, d = call("POST", "/api/me/verify/email/confirm", {"code": last_code()}, tok2)
check(f"after {app.CODE_TRIES} wrong codes even the right one is refused -> 429", s == 429 and d["detail"] == ru("verify_tries"), (s, d))
call("POST", "/api/me/verify/email", {"email": "brute@example.org"}, tok2)
call("POST", "/api/me/verify/email", {"email": "brute2@example.org"}, tok2)
s, d = call("POST", "/api/me/verify/email", {"email": "brute3@example.org"}, tok2)
check("4th code request within 10 min (same account) -> 429", s == 429 and d["detail"] == ru("verify_limit"), (s, d))
s, d = call("POST", "/api/me/verify/email", {"email": "not-an-email"}, tok2)
check("invalid e-mail -> 400", s == 400, (s, d))
with app.db() as c:
    c.execute("UPDATE contact_codes SET expires_at = '2000-01-01T00:00:00+00:00'")
app.sos_cleanup()
with app.db() as c:
    check("expired codes are purged by the cleanup", c.execute("SELECT COUNT(*) FROM contact_codes").fetchone()[0] == 0)

# ---------------------------------------------------------------- 3. Telegram verification via the bot
uid3, tok3 = user("tg_user")
s, d = call("POST", "/api/me/verify/telegram", None, tok3)
link = d.get("url", "")
check("verify Telegram: one-time deep link t.me/<bot>?start=verify_<token>",
      s == 200 and re.fullmatch(r"https://t\.me/khalen_sos_test_bot\?start=verify_[A-Za-z0-9_-]{32}", link), (s, d))
token = link.split("verify_", 1)[1]
CHAT = 4242424242
TG.clear()
upd = {"update_id": 1, "message": {"message_id": 1, "date": 0, "text": f"/start verify_{token}",
                                   "chat": {"id": CHAT, "type": "private"}, "from": {"id": CHAT, "language_code": "ru"}}}
s, _ = call("POST", "/api/telegram/webhook", upd, headers=HOOK)
reply = next((p for m, p in reversed(TG) if m == "sendMessage"), {})
check("bot replies «Аккаунт Khalen K успешно подтверждён!»", s == 200 and "Аккаунт Khalen K успешно подтверждён!" in reply.get("text", ""), reply)
s, me3 = call("GET", "/api/me", None, tok3)
check("account verified via Telegram", me3["contact_verified"] and me3["verified_channel"] == "telegram", me3)
with app.db() as c:
    u3 = dict(c.execute("SELECT * FROM users WHERE id = ?", (uid3,)).fetchone())
check("users: HMAC of the chat id only — no chat id in the row",
      u3["verified_hash"] == app.contact_hash("telegram", CHAT) and str(CHAT) not in json.dumps(u3), u3)
TG.clear()
call("POST", "/api/telegram/webhook", {**upd, "update_id": 2}, headers=HOOK)
reply = next((p for m, p in reversed(TG) if m == "sendMessage"), {})
check("a used link cannot verify again", "устарела или уже использована" in reply.get("text", ""), reply)
uid9, tok9 = user("tg_expired")
d = call("POST", "/api/me/verify/telegram", None, tok9)[1]
with app.db() as c:
    c.execute("UPDATE contact_codes SET expires_at = '2000-01-01T00:00:00+00:00' WHERE user_id = ?", (uid9,))
call("POST", "/api/telegram/webhook", {**upd, "update_id": 3, "message": {**upd["message"], "text": "/start verify_" + d["url"].split("verify_")[1]}}, headers=HOOK)
check("an expired link does not verify", call("GET", "/api/me", None, tok9)[1]["contact_verified"] is False)

# ---------------------------------------------------------------- 4. compliance gate (consent_required) everywhere
uid4, tok4 = user("old_consent")
with app.db() as c:
    c.execute("UPDATE users SET consent_version = 'v0-old' WHERE id = ?", (uid4,))
for method, path, body in [("POST", "/api/victories", {"title": "Тест", "before": "0123456789 abc", "after": "0123456789 abc", "consent": True}),
                           ("POST", "/api/sos", ALERT), ("POST", "/api/sos/1/report", REPORT), ("POST", "/api/lawyer/run", None),
                           ("POST", "/api/me/verify/email", {"email": "x@example.org"}), ("POST", "/api/me/verify/telegram", None)]:
    s, d = call(method, path, body, tok4)
    check(f"consent gate: {method} {path} -> 403 consent_required", s == 403 and (d or {}).get("code") == "consent_required", (s, d))
s, d = call("GET", "/api/me", None, tok4)
check("…while /api/me still works (profile, consent button, account deletion stay reachable)", s == 200 and d["consent_current"] is False, (s, d))
s, d = call("POST", "/api/consent", {"consent": True}, tok4)
s, d = call("POST", "/api/sos", ALERT, tok4)
check("v89: consent given but no confirmed e-mail / Telegram -> SOS 403 contact_required", s == 403 and d.get("code") == "contact_required", (s, d))
with app.db() as c:
    c.execute("UPDATE users SET contact_verified = 1, verified_channel = 'email', verified_hash = ? WHERE id = ?", (hashlib.sha256(b'old-consent').hexdigest(), uid4))
s, d = call("POST", "/api/sos", ALERT, tok4)
check("after «Confirm» the same user can post an SOS alert (202: the AI check in the background)", s == 202, (s, d))
alert1 = d["id"]

# ---------------------------------------------------------------- 5. closing alerts: registry volunteers / shelters only
s, d = call("POST", f"/api/sos/{alert1}/report", REPORT, tok)
check("plain user WITH a confirmed e-mail but not in sos_volunteers -> 403 volunteer_required",
      s == 403 and d.get("code") == "volunteer_required" and d["detail"] == ru("sos_volunteer_only"), (s, d))
s, feed = call("GET", "/api/sos?region=ala", cookie=tok)
check("…the feed shows no «close» button to them (can_report false)", feed and all(not a["can_report"] for a in feed), feed)
check("…/api/me can_close_reports false", call("GET", "/api/me", None, tok)[1]["can_close_reports"] is False)

# self-subscription with the SAME e-mail (different case): pending is not enough
s, _ = call("POST", "/api/sos/subscribe", {"region": "ala", "email": "VOLUNTEER.ann@example.ORG ", "consent": True})
check("volunteer subscribes with the same e-mail", s == 202, s)
s, d = call("POST", f"/api/sos/{alert1}/report", REPORT, tok)
check("unconfirmed subscription (is_verified = 0) does not grant the right", s == 403 and d.get("code") == "volunteer_required", (s, d))
with app.db() as c:
    vtoken = c.execute("SELECT verify_token FROM sos_volunteers WHERE destination = 'volunteer.ann@example.org'").fetchone()[0]
call("GET", f"/api/sos/verify?token={vtoken}")
check("confirmed volunteer: /api/me can_close_reports true", call("GET", "/api/me", None, tok)[1]["can_close_reports"] is True)
s, feed = call("GET", "/api/sos?region=ala", cookie=tok)
check("…and the feed offers «close with a photo report»", any(a["id"] == alert1 and a["can_report"] for a in feed), feed)
s, d = call("POST", f"/api/sos/{alert1}/report", REPORT, tok)
check("confirmed e-mail volunteer closes the alert with a photo report", s == 200 and d["status"] == "resolved", (s, d))

# unsubscribing revokes the right
with app.db() as c:
    unsub = c.execute("SELECT unsubscribe_token FROM sos_volunteers WHERE destination = 'volunteer.ann@example.org'").fetchone()[0]
call("GET", f"/api/sos/unsubscribe?token={unsub}")
s, d = call("POST", "/api/sos", ALERT, t_admin)
alert2 = d["id"]
s, d = call("POST", f"/api/sos/{alert2}/report", REPORT, tok)
check("after unsubscribing the right to close is revoked at once", s == 403 and d.get("code") == "volunteer_required", (s, d))

# Telegram volunteer: account verified via the bot + the same chat subscribed to a region through the bot
s, d = call("POST", f"/api/sos/{alert2}/report", REPORT, tok3)
check("Telegram-verified user without a bot subscription -> 403", s == 403 and d.get("code") == "volunteer_required", (s, d))
cb = {"update_id": 9, "callback_query": {"id": "q", "data": "r:ru:ala", "from": {"id": CHAT},
                                         "message": {"message_id": 5, "chat": {"id": CHAT, "type": "private"}}}}
call("POST", "/api/telegram/webhook", cb, headers=HOOK)
s, d = call("POST", f"/api/sos/{alert2}/report", REPORT, tok3)
check("…after subscribing that chat in the bot -> closes the alert", s == 200 and d["status"] == "resolved", (s, d))
call("POST", "/api/telegram/webhook", {"update_id": 10, "message": {"message_id": 1, "date": 0, "text": "/stop",
                                                                    "chat": {"id": CHAT, "type": "private"}, "from": {"id": CHAT}}}, headers=HOOK)
check("/stop in the bot revokes the right", call("GET", "/api/me", None, tok3)[1]["can_close_reports"] is False)

# shelter added by the administrator
uid5, tok5 = user("shelter_user")
verify_email(tok5, "help@shelter.kz")
s, d = call("POST", "/api/sos", ALERT, t_admin)
alert3 = d["id"]
s, d = call("POST", f"/api/sos/{alert3}/report", REPORT, tok5)
check("shelter account before the admin adds it -> 403", s == 403 and d.get("code") == "volunteer_required", (s, d))
s, d = call("POST", "/api/admin/sos/volunteers", {"region": "ast", "destination": "Help@Shelter.kz", "label": "Приют"}, t_admin)
check("admin adds the shelter to the registry", s == 201, (s, d))
s, d = call("POST", f"/api/sos/{alert3}/report", REPORT, tok5)
check("…now the shelter can close alerts with a photo report (any region)", s == 200 and d["status"] == "resolved", (s, d))

# administrator: always
s, d = call("POST", "/api/sos", ALERT, t_admin)
s, d = call("POST", f"/api/sos/{d['id']}/report", REPORT, t_admin)
check("administrator khalen can always close (and is verified by default)", s == 200 and call("GET", "/api/me", None, t_admin)[1]["contact_verified"], (s, d))

# ---------------------------------------------------------------- 6. SOS 24/7 in sleep mode
app.set_sleep(True)
open_checks = [
    ("GET", "/api/sos/config", None, None, 200), ("GET", "/api/sos?region=ala", None, None, 200),
    ("GET", "/api/sos?view=reports", None, None, 200), ("GET", f"/api/sos/alert/{alert1}", None, None, 200),
    ("GET", "/api/geo/detect", None, None, 200), ("GET", "/api/sos/photos/1_1.jpg", None, None, 404),
    ("POST", "/api/sos/subscribe", {"region": "ala", "email": "bad", "consent": True}, None, 400),
    ("GET", "/api/sos/verify?token=nope", None, None, 303), ("GET", "/api/sos/unsubscribe?token=nope", None, None, 303),
    ("POST", "/api/telegram/webhook", {"update_id": 99}, None, 403),
    ("POST", "/api/sos", {**ALERT, "description": "Кот застрял на крыше, нужна помощь"}, tok4, 202),
    ("POST", "/api/me/verify/telegram", None, tok4, 200),
    ("POST", "/api/register", {"username": "night_vol", "password": "Str0ng-pass", "consent": True}, None, 400),
]
for method, path, body, cookie, want in open_checks:
    s, d = call(method, path, body, cookie)
    check(f"sleep mode: {method} {path} works (-> {want}, not 503)", s == want, (s, d))
# the whole sign-up (Telegram) works while the platform sleeps — volunteers can always join SOS
s, d = call("POST", "/api/register", {"username": "night_vol", "password": "Str0ng-pass", "consent": True, "channel": "telegram"})
reg_tok, link = d.get("reg_token"), (d.get("url") or "").split("start=")[-1]
call("POST", "/api/telegram/webhook", {"update_id": 77, "message": {"message_id": 1, "date": 0, "text": f"/start {link}",
                                                                   "chat": {"id": 98765, "type": "private"}, "from": {"id": 98765}}},
     None, HOOK)
s2, d2 = call("POST", "/api/register/status", {"reg_token": reg_tok})
s3, _ = call("POST", "/api/login", {"username": "night_vol", "password": "Str0ng-pass"})
check("sleep mode: sign-up via Telegram (202 -> bot -> 201) and then login work", s == 202 and s2 == 201 and s3 == 200, (s, s2, s3))
s, d = call("POST", "/api/sos", ALERT, t_admin)
s, d = call("POST", f"/api/sos/{d['id']}/report", REPORT, tok5)
check("sleep mode: a registry shelter closes an alert with a photo report", s == 200, (s, d))
for method, path, body, cookie in [("GET", "/api/victories", None, None), ("GET", "/api/victories/tags", None, None),
                                   ("POST", "/api/lawyer/run", None, tok), ("POST", "/api/victories", {"title": "x"}, tok),
                                   ("POST", "/api/analytics/hit", {"event": "page_view"}, None)]:
    s, d = call(method, path, body, cookie)
    check(f"sleep mode: the rest of the site is closed — {method} {path} -> 503", s == 503 and d.get("sleep"), (s, d))
s, d = call("POST", "/api/lawyer/run", None, t_admin)
check("sleep mode: khalen still has full access", s == 200, (s, d))
app.set_sleep(False)
js = open(os.path.join(_paths.WEB, "app.js"), encoding="utf-8").read()
check("interface: the SOS tab (and sign-in for volunteers) stays reachable during sleep mode — unless SOS is under revision",
      "const sleepOpenViews = () => (sosOff ? ['account'] : ['sos', 'account']);" in js, "sleepOpenViews missing in app.js")
check("interface: every AI run goes through the server gate (POST /api/lawyer/analyze-stream), no client-side counting",
      "fetch('/api/lawyer/analyze-stream'" in js and "track('ai_analysis')" not in js, "lawyer/analyze-stream gate missing in app.js")

# ---------------------------------------------------------------- 7. no plain contacts anywhere in `users`
with app.db() as c:
    dump = json.dumps([dict(r) for r in c.execute("SELECT * FROM users")], ensure_ascii=False).lower()
    hashes = [r[0] for r in c.execute("SELECT verified_hash FROM users WHERE verified_hash IS NOT NULL")]
for needle in ("@", "example.org", "shelter.kz", str(CHAT)):
    check(f"users table contains no «{needle}»", needle not in dump, needle)
check("every verified_hash is a 64-hex HMAC-SHA256", hashes and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes), hashes)

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all access checks passed'}")
raise SystemExit(1 if fails else 0)
