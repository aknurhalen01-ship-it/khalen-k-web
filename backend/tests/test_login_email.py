"""Signing in by the username OR the e-mail confirmed at sign-up (Zero-PII: HMAC match in memory, nothing stored).
Real ASGI app, throw-away DB: python test_login_email.py
 1. a confirmed e-mail + the right password -> 200 and a session (any letter case, spaces around)
 2. a confirmed e-mail + a wrong password -> the usual 401 bad_credentials
 3. a blocked account: a wrong password -> the same 401 (the ban is not revealed); the right one -> 403 account_banned
    with khalen's reason and the date (KZ / RU / EN)
 4. an unknown / unconfirmed / Telegram-confirmed / malformed address -> the same 401 bad_credentials
 5. a Google-only account (no password hash) with a confirmed e-mail -> 401
 6. the administrator signs in by the username only — its e-mail is not a second identifier
 7. the username sign-in works as before; a login of 254 characters is accepted by the model, 255 -> 422
 8. Zero-PII / Zero-Log: the address is not in the DB files and not in the server output"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import contextlib
import io
import json
import os
import re
import tempfile

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"),
                   "GEOIP_PATH": "/nonexistent.mmdb", "GEMINI_API_KEY": "", "TELEGRAM_BOT_TOKEN": "123456:TEST",
                   "TELEGRAM_BOT_USERNAME": "khalen_sos_bot", "TELEGRAM_WEBHOOK_SECRET": "hook-secret"})
import bcrypt  # noqa: E402
import httpx  # noqa: E402
import jwt  # noqa: E402

import app  # noqa: E402
import mailer  # noqa: E402
from messages import MESSAGES  # noqa: E402

app._init_db()
app.set_sos_disabled(False)
app.set_victories_submit_disabled(False)
fails = []
MAILS, TG = [], []
OUT = io.StringIO()


def transport(request):
    body = json.loads(request.content or b"{}")
    if request.url.host == "api.resend.com":
        MAILS.append(body)
        return httpx.Response(200, json={"id": "m"})
    TG.append((request.url.path.rsplit("/", 1)[-1], body))
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})


mailer._transport = httpx.MockTransport(transport)
mailer.RESEND_API_KEY = "re_test"
HOOK = [("x-telegram-bot-api-secret-token", "hook-secret")]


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
    sc = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
          "path": p, "raw_path": p.encode(), "query_string": q.encode(), "root_path": "", "headers": hdrs,
          "client": ("127.0.0.1", 1), "server": ("test", 80)}
    out = {"body": b"", "headers": []}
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
            out["headers"] = [(k.decode().lower(), v.decode()) for k, v in msg.get("headers", [])]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    with contextlib.redirect_stdout(OUT):
        await app.app(sc, receive, send)
    return out


HDR = {}


def call(method, path, body=None, cookie=None, headers=()):
    out = asyncio.run(_call(method, path, body, cookie, headers))
    HDR.clear()
    HDR.update({k: v for k, v in out["headers"] if k != "set-cookie"})
    try:
        data = json.loads(out["body"]) if out["body"] else None
    except ValueError:
        data = out["body"]
    tok = next((v.split(";", 1)[0].split("=", 1)[1] for k, v in out["headers"]
                if k == "set-cookie" and v.startswith("khalen_token=") and "=;" not in v.split(";", 1)[0] + ";"), None)
    return out["status"], data, tok


def bot(chat, text, lang="ru"):
    TG.clear()
    call("POST", "/api/telegram/webhook", {"update_id": 1, "message": {
        "message_id": 1, "date": 0, "text": text, "chat": {"id": chat, "type": "private"},
        "from": {"id": chat, "language_code": lang}}}, headers=HOOK)
    return next((p.get("text", "") for m, p in reversed(TG) if m == "sendMessage"), "")


def make_user(name, password="User-pass-111", channel=None, value=None, admin=False):
    with app.db() as c:
        uid = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                        "created_at, is_admin, consent_version, consent_given_at) VALUES (?,?,?,0,?,?,?,?,?)",
                        (name, name.lower(), bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode(), app._today(),
                         app._iso(app._utcnow()), 1 if admin else 0, app.CONSENT_VERSION, app._iso(app._utcnow()))).lastrowid
        if channel:
            c.execute("UPDATE users SET contact_verified = 1, verified_channel = ?, verified_hash = ? WHERE id = ?",
                      (channel, app.contact_hash(channel, value), uid))
    return uid


def row(uid):
    with app.db() as c:
        return dict(c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())


def actions(uid=None):
    with app.db() as c:
        if uid is None:
            return [dict(r) for r in c.execute("SELECT * FROM admin_actions ORDER BY id")]
        return [dict(r) for r in c.execute("SELECT * FROM admin_actions WHERE user_id = ? ORDER BY id", (uid,))]


def login(name, password, lang="ru"):
    return call("POST", "/api/login", {"username": name, "password": password}, headers=[("x-lang", lang)])


def ban(uid, reason, tok):
    return call("POST", f"/api/admin/accounts/{uid}/ban", {"reason": reason}, cookie=tok)



def login(name, password, lang="ru"):
    return call("POST", "/api/login", {"username": name, "password": password}, headers=[("x-lang", lang)])


PW = "User-pass-111"
ADMIN_PW = "Admin-pass-123"
admin_id = make_user("khalen", ADMIN_PW, "email", "boss@example.kz", admin=True)
st, _, ADM = login("khalen", ADMIN_PW)
check("setup: the administrator is signed in by the username", st == 200 and ADM)
alice = make_user("alice", PW, "email", "Alice.Doe@Example.KZ")
tina = make_user("tina", PW, "telegram", "424242")
plain = make_user("plain", PW)                       # no confirmed contact

# 1. success
for ident in ("alice.doe@example.kz", "  ALICE.DOE@EXAMPLE.KZ  ", "Alice.Doe@Example.KZ"):
    st, data, tok = login(ident, PW)
    check(f"e-mail sign-in ({ident.strip()!r}) -> 200, a session for the right account",
          st == 200 and tok and data["username"] == "alice", (st, data))
st, me, _ = call("GET", "/api/me", cookie=tok)
check("…the session belongs to alice", st == 200 and me["username"] == "alice", (st, me))

# 2. wrong password
st, data, tok = login("alice.doe@example.kz", "Wrong-pass-000")
check("e-mail + a wrong password -> 401 bad_credentials, no cookie",
      st == 401 and data["detail"] == MESSAGES["bad_credentials"]["ru"] and tok is None, (st, data))

# 3. blocked
st, _, _ = call("POST", f"/api/admin/accounts/{alice}/ban", {"reason": "Спам в ленте побед"}, cookie=ADM)
check("setup: alice is blocked", st == 200)
st, data, tok = login("alice.doe@example.kz", "Wrong-pass-000")
check("blocked + a wrong password -> the same 401 (the ban is not revealed)",
      st == 401 and data["detail"] == MESSAGES["bad_credentials"]["ru"] and tok is None, (st, data))
for lang, word in (("ru", "khalen заблокировал ваш аккаунт"), ("kk", "khalen сіздің аккаунтыңызды бұғаттады"),
                   ("en", "khalen blocked your account")):
    st, data, tok = login("alice.doe@example.kz", PW, lang)
    check(f"blocked + the right password ({lang}) -> 403 account_banned with the reason, no cookie",
          st == 403 and data.get("code") == "account_banned" and word in data["detail"]
          and "Спам в ленте побед" in data["detail"] and tok is None, (st, data))
call("POST", f"/api/admin/accounts/{alice}/unban", {}, cookie=ADM)
check("unblocked: the e-mail sign-in works again", login("alice.doe@example.kz", PW)[0] == 200)

# 4. no such confirmed e-mail
for ident in ("nobody@example.kz", "424242@telegram.org", "plain@example.kz", "not-an-email@", "@", "a@b", "x" * 60 + "@" + "y" * 60):
    st, data, tok = login(ident, PW)
    check(f"unknown / unconfirmed / malformed ({ident[:20]!r}) -> 401 bad_credentials",
          st == 401 and data["detail"] == MESSAGES["bad_credentials"]["ru"] and tok is None, (st, data))
with app.db() as c:                                   # an unconfirmed contact must not match even with the right hash
    c.execute("UPDATE users SET contact_verified = 0, verified_channel = 'email', verified_hash = ? WHERE id = ?",
              (app.contact_hash("email", "plain@example.kz"), plain))
check("an e-mail whose confirmation is not finished -> 401", login("plain@example.kz", PW)[0] == 401)

# 5. Google-only
with app.db() as c:
    g = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, created_at, "
                  "consent_version, consent_given_at, google_sub_hash, contact_verified, verified_channel, verified_hash) "
                  "VALUES ('gina','gina','!',0,?,?,?,?,?,1,'email',?)",
                  (app._today(), app._now_iso(), app.CONSENT_VERSION, app._now_iso(), app.google_sub_hash("g-sub-1"),
                   app.contact_hash("email", "gina@gmail.com"))).lastrowid
check("a Google-only account (no password) with a confirmed e-mail -> 401", login("gina@gmail.com", "!")[0] == 401
      and login("gina@gmail.com", PW)[0] == 401)

# 6. the administrator
st, data, tok = login("boss@example.kz", ADMIN_PW)
check("the administrator's e-mail is not a sign-in identifier -> 401", st == 401 and tok is None, (st, data))
check("…the username still works", login("khalen", ADMIN_PW)[0] == 200)

# 7. the username path and the length limit
check("username sign-in as before", login("tina", PW)[0] == 200 and login("TINA", PW)[0] == 200)
check("a 254-character identifier is accepted by the model (-> 401, not 422)", login("a" * 243 + "@example.kz", PW)[0] == 401)
check("255 characters -> 422", login("a" * 244 + "@example.kz", PW)[0] == 422)

# 8. Zero-PII / Zero-Log
blobs = b"".join(open(f, "rb").read() for f in (os.environ["KHALEN_DB"], os.environ["KHALEN_DB"] + "-wal") if os.path.exists(f))
check("Zero-PII: no address in the DB files", all(x.encode() not in blobs.lower()
      for x in ("alice.doe@example.kz", "nobody@example.kz", "boss@example.kz", "gina@gmail.com")))
log = OUT.getvalue().lower()
check("Zero-Log: no address in the server output", "@example.kz" not in log and "gmail.com" not in log, log[-400:])

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all e-mail sign-in checks passed'}")
raise SystemExit(1 if fails else 0)
