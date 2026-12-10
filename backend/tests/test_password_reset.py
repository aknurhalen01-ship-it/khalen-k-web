"""Password recovery by the CONFIRMED e-mail / Telegram (Zero-PII). Real ASGI app, throw-away DB, Resend + Telegram
mocked: python test_password_reset.py

 1. e-mail: code -> new password -> the old password fails, the old session ends, the new password signs in
 2. Telegram: /start reset_<token> -> the code in the chat (user's language) -> new password
 3. brute force: the 5th wrong code burns it; a code expires after 15 minutes; a code works only once
 4. the administrator «khalen» can never be reset; an unknown e-mail gets the same answer as a known one
 + account integrity: until the RIGHT code the users row is not touched — the old password and the old
   session keep working through requests, wrong codes and an expired / burnt code"""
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
                   "TELEGRAM_BOT_USERNAME": "khalen_sos_bot", "TELEGRAM_WEBHOOK_SECRET": "hook-secret"})
import bcrypt  # noqa: E402
import httpx  # noqa: E402

import app  # noqa: E402
import mailer  # noqa: E402
from messages import MESSAGES  # noqa: E402

app._init_db()
fails = []
MAILS, TG = [], []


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
    hdrs = [(b"host", b"test"), (b"content-type", b"application/json")] + [(k.encode(), v.encode()) for k, v in headers]
    if cookie:
        hdrs.append((b"cookie", f"khalen_token={cookie}".encode()))
    sc = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
          "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": hdrs,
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

    await app.app(sc, receive, send)
    return out


def call(method, path, body=None, cookie=None, headers=()):
    out = asyncio.run(_call(method, path, body, cookie, headers))
    try:
        data = json.loads(out["body"]) if out["body"] else None
    except ValueError:
        data = out["body"]
    tok = next((v.split(";", 1)[0].split("=", 1)[1] for k, v in out["headers"]
                if k == "set-cookie" and v.startswith("khalen_token=")), None)
    return out["status"], data, tok


def bot_start(chat, text, lang="ru"):
    TG.clear()
    call("POST", "/api/telegram/webhook", {"update_id": 1, "message": {
        "message_id": 1, "date": 0, "text": text, "chat": {"id": chat, "type": "private"},
        "from": {"id": chat, "language_code": lang}}}, headers=HOOK)
    return next((p.get("text", "") for m, p in reversed(TG) if m == "sendMessage"), "")


def mail_code():
    return re.search(r"Khalen K: (\d{6})", MAILS[-1]["text"]).group(1)


def make_user(name, password, channel=None, value=None, admin=False):
    with app.db() as c:
        uid = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                        "created_at, is_admin) VALUES (?,?,?,0,?,?,?)",
                        (name, name.lower(), bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode(), app._today(),
                         app._iso(app._utcnow()), 1 if admin else 0)).lastrowid
        if channel:
            c.execute("UPDATE users SET contact_verified = 1, verified_channel = ?, verified_hash = ? WHERE id = ?",
                      (channel, app.contact_hash(channel, value), uid))
    return uid


def user_row(uid):
    with app.db() as c:
        return dict(c.execute("SELECT password_hash, session_epoch, contact_verified, verified_hash FROM users WHERE id = ?",
                              (uid,)).fetchone())


def login(name, password):
    st, _, tok = call("POST", "/api/login", {"username": name, "password": password})
    return st, tok


def me_ok(tok):
    return call("GET", "/api/me", cookie=tok)[0] == 200


def resets():
    with app.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM password_resets")]


ru_bad = MESSAGES["reset_bad"]["ru"]

# ================================================================ 1. e-mail, full cycle (+ integrity before the code)
OLD, NEW = "Old-pass-111", "New-pass-222"
uid = make_user("alice", OLD, "email", "alice@example.com")
st, old_tok = login("alice", OLD)
check("e-mail: the owner is signed in before the recovery", st == 200 and me_ok(old_tok))
before = user_row(uid)

MAILS.clear()
st, data, _ = call("POST", "/api/password/reset/email", {"email": "  Alice@Example.COM "})
check("e-mail: step 1 answers {sent: true}", st == 200 and data == {"sent": True, "expires_in": 900}, (st, data))
check("e-mail: one code e-mail went to the normalised address", len(MAILS) == 1 and MAILS[0]["to"] in (["alice@example.com"], "alice@example.com"), MAILS)
code = mail_code()
rows = resets()
check("e-mail: the reset row keeps hashes only (no address, no code)",
      len(rows) == 1 and "alice" not in json.dumps(rows) and code not in json.dumps(rows), rows)
wrong = "000000" if code != "000000" else "111111"
st, data, _ = call("POST", "/api/password/reset/confirm", {"channel": "email", "email": "alice@example.com", "code": wrong, "password": NEW})
check("e-mail: a wrong code -> 400 reset_bad", st == 400 and data.get("code") == "reset_bad", (st, data))
# INTEGRITY: request + wrong code changed nothing in users — the old password and the old session still work
check("integrity: the users row is untouched before the right code", user_row(uid) == before)
check("integrity: the old session still works before the right code", me_ok(old_tok))
check("integrity: the old password still signs in before the right code", login("alice", OLD)[0] == 200)
check("integrity: the new password does not sign in yet", login("alice", NEW)[0] == 401)

st, data, new_tok = call("POST", "/api/password/reset/confirm",
                         {"channel": "email", "email": "ALICE@example.com", "code": code, "password": NEW})
check("e-mail: the right code + a new password -> 200 and a fresh session", st == 200 and data["username"] == "alice" and new_tok, (st, data))
check("e-mail: the fresh session works", me_ok(new_tok))
check("e-mail: the OLD session is ended", not me_ok(old_tok))
check("e-mail: the old password no longer signs in", login("alice", OLD)[0] == 401)
st, tok2 = login("alice", NEW)
check("e-mail: the new password signs in", st == 200 and me_ok(tok2))
check("e-mail: session_epoch went up by one", user_row(uid)["session_epoch"] == before["session_epoch"] + 1)
check("e-mail: the confirmed contact hash is kept", user_row(uid)["verified_hash"] == before["verified_hash"])
check("e-mail: the reset row is consumed", resets() == [])
st, data, _ = call("POST", "/api/password/reset/confirm", {"channel": "email", "email": "alice@example.com", "code": code, "password": "Other-pass-333"})
check("e-mail: the same code cannot be used twice", st == 400 and data.get("code") == "reset_bad", (st, data))

# ================================================================ 2. Telegram, full cycle
CHAT = 555001
uid_tg = make_user("bob", OLD, "telegram", str(CHAT))
st, bob_old = login("bob", OLD)
before = user_row(uid_tg)
st, data, _ = call("POST", "/api/password/reset/telegram", {})
token = (data or {}).get("reset_token", "")
check("telegram: step 1 gives a one-time bot link", st == 200 and data["url"] == f"https://t.me/khalen_sos_bot?start=reset_{token}", (st, data))
check("telegram: only the HMAC of the token is stored", token and token not in json.dumps(resets()))
check("telegram: a code before the bot step is refused",
      call("POST", "/api/password/reset/confirm", {"channel": "telegram", "reset_token": token, "code": "123456", "password": NEW})[0] == 400)
text = bot_start(CHAT, f"/start reset_{token}", "kk")
m = re.search(r"<code>(\d{6})</code>", text)
check("telegram: the bot sends a 6-digit code in the user's language (kk)", m and "Құпиясөзді қалпына келтіру коды" in text, text)
tg_code = m.group(1) if m else ""
check("telegram: the code is not stored in clear", tg_code and tg_code not in json.dumps(resets()))
check("integrity: telegram — users untouched, the old session works before the code",
      user_row(uid_tg) == before and me_ok(bob_old) and login("bob", OLD)[0] == 200)
check("telegram: the same link cannot issue a second code", "устарела" in bot_start(CHAT, f"/start reset_{token}", "ru"))
st, data, bob_new = call("POST", "/api/password/reset/confirm",
                         {"channel": "telegram", "reset_token": token, "code": tg_code, "password": NEW})
check("telegram: code + new password -> 200", st == 200 and data["username"] == "bob", (st, data))
check("telegram: old session ended, old password fails, new one works",
      not me_ok(bob_old) and me_ok(bob_new) and login("bob", OLD)[0] == 401 and login("bob", NEW)[0] == 200)
# a chat that is not confirmed for any account
st, data, _ = call("POST", "/api/password/reset/telegram", {})
text = bot_start(999999, f"/start reset_{data['reset_token']}", "en")
check("telegram: an unknown chat gets «not confirmed», no code", "not confirmed" in text and "<code>" not in text, text)
check("telegram: a forged token -> «expired / used»", "expired" in bot_start(CHAT, "/start reset_" + "A" * 32, "en"))

# ================================================================ 3. brute force and expiry
uid_c = make_user("carol", OLD, "email", "carol@example.com")
st, carol_old = login("carol", OLD)
before = user_row(uid_c)
MAILS.clear()
call("POST", "/api/password/reset/email", {"email": "carol@example.com"})
code = mail_code()
wrong = [f"{(int(code) + i) % 10 ** 6:06d}" for i in range(1, 6)]
for w in wrong:
    st, data, _ = call("POST", "/api/password/reset/confirm", {"channel": "email", "email": "carol@example.com", "code": w, "password": NEW})
check("brute force: 5 wrong codes -> the code is burnt (row deleted)", resets() == [])
st, data, _ = call("POST", "/api/password/reset/confirm", {"channel": "email", "email": "carol@example.com", "code": code, "password": NEW})
check("brute force: even the right code fails after 5 wrong ones", st == 400 and data.get("code") == "reset_bad", (st, data))
check("integrity: after a burnt code the account, password and session are intact",
      user_row(uid_c) == before and me_ok(carol_old) and login("carol", OLD)[0] == 200)
# 4 wrong codes do not burn it yet
MAILS.clear()
call("POST", "/api/password/reset/email", {"email": "carol@example.com"})
code = mail_code()
for w in [f"{(int(code) + i) % 10 ** 6:06d}" for i in range(1, 5)]:
    call("POST", "/api/password/reset/confirm", {"channel": "email", "email": "carol@example.com", "code": w, "password": NEW})
check("brute force: 4 wrong codes are counted, the row survives", len(resets()) == 1 and resets()[0]["attempts"] == 4)
# expiry: 15 minutes
with app.db() as c:
    c.execute("UPDATE password_resets SET expires_at = ?", (app._iso(app._utcnow() - app.dt.timedelta(seconds=1)),))
st, data, _ = call("POST", "/api/password/reset/confirm", {"channel": "email", "email": "carol@example.com", "code": code, "password": NEW})
check("expiry: a code older than 15 minutes is refused", st == 400 and data.get("code") == "reset_bad", (st, data))
check("expiry: CODE_TTL is 15 minutes, CODE_TRIES is 5", app.CODE_TTL.total_seconds() == 900 and app.CODE_TRIES == 5)
check("integrity: after an expired code the account, password and session are intact",
      user_row(uid_c) == before and me_ok(carol_old) and login("carol", OLD)[0] == 200)
# a weak new password burns no attempt
MAILS.clear()
call("POST", "/api/password/reset/email", {"email": "carol@example.com"})
st, data, _ = call("POST", "/api/password/reset/confirm", {"channel": "email", "email": "carol@example.com", "code": "000000", "password": "123"})
check("a too short new password -> 400, no attempt spent", st == 400 and resets()[-1]["attempts"] == 0, (st, data, resets()))

# ================================================================ 4. administrator and no enumeration
ADMIN_PW = "Admin-pass-123"
admin_id = make_user("khalen", ADMIN_PW, "email", "owner@example.com", admin=True)
with app.db() as c:
    c.execute("UPDATE users SET verified_hash = ? WHERE id = ?", (app.contact_hash("email", "owner@example.com"), admin_id))
admin_before = user_row(admin_id)
MAILS.clear()
r_admin = call("POST", "/api/password/reset/email", {"email": "owner@example.com"})
r_unknown = call("POST", "/api/password/reset/email", {"email": "nobody@example.com"})
r_known = call("POST", "/api/password/reset/email", {"email": "alice@example.com"})
check("no enumeration: admin / unknown / known e-mail get the SAME status and body",
      r_admin[:2] == r_unknown[:2] == r_known[:2] == (200, {"sent": True, "expires_in": 900}), (r_admin, r_unknown, r_known))
check("admin: no code e-mail for the administrator, none for an unknown address",
      len(MAILS) == 1 and "alice@example.com" in json.dumps(MAILS[0]["to"]), MAILS)
check("admin: no reset row was created for the administrator", all(r["user_id"] != admin_id for r in resets()))
for guess in ("000000", "123456"):
    st, data, _ = call("POST", "/api/password/reset/confirm", {"channel": "email", "email": "owner@example.com", "code": guess, "password": NEW})
check("admin: confirm for the admin address -> the same 400 reset_bad", st == 400 and data.get("code") == "reset_bad")
# even a reset row forced into the DB for the admin is refused at confirm
with app.db() as c:
    lk = app.contact_hash("email", "owner@example.com")
    c.execute("INSERT INTO password_resets (channel, lookup_hash, user_id, secret_hash, created_at, expires_at) VALUES ('email',?,?,?,?,?)",
              (lk, admin_id, app._reset_code_hash(lk, "424242"), app._iso(app._utcnow()), app._iso(app._utcnow() + app.CODE_TTL)))
st, data, _ = call("POST", "/api/password/reset/confirm", {"channel": "email", "email": "owner@example.com", "code": "424242", "password": NEW})
check("admin: even a valid code for the admin is refused", st == 400 and user_row(admin_id) == admin_before, (st, data))
check("admin: the admin password still works", login("khalen", ADMIN_PW)[0] == 200)
# the admin's Telegram
with app.db() as c:
    c.execute("UPDATE users SET verified_channel = 'telegram', verified_hash = ? WHERE id = ?", (app.contact_hash("telegram", "777"), admin_id))
st, data, _ = call("POST", "/api/password/reset/telegram", {})
text = bot_start(777, f"/start reset_{data['reset_token']}", "ru")
check("admin: the bot sends no code to the admin's chat", "<code>" not in text and "не подтверждён" in text, text)
check("admin: login «khalen» is protected by name too", app.is_protected_account({"username_lc": "khalen", "is_admin": 0}) is True)
# per-address mail limit (≤ 3 in 10 minutes), counted for unknown addresses too
codes = [call("POST", "/api/password/reset/email", {"email": "spam@example.com"})[0] for _ in range(4)]
check("rate limit: the 4th request for one address in 10 min -> 429", codes == [200, 200, 200, 429], codes)
# Google-only account: no reset
with app.db() as c:
    gid = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, created_at, "
                    "contact_verified, verified_channel, verified_hash) VALUES ('gina','gina','google:x',0,?,?,1,'email',?)",
                    (app._today(), app._iso(app._utcnow()), app.contact_hash("email", "gina@example.com"))).lastrowid
MAILS.clear()
st, data, _ = call("POST", "/api/password/reset/email", {"email": "gina@example.com"})
check("google-only account: the same answer, no e-mail", st == 200 and data["sent"] and MAILS == [])

print()
print("ALL OK" if not fails else f"FAILED: {len(fails)}")
raise SystemExit(1 if fails else 0)
