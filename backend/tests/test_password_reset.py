"""Password recovery v2 by the CONFIRMED e-mail / Telegram: a one-time 15-minute LINK and a 15-minute resend cooldown
(Zero-PII). Real ASGI app, throw-away DB, Resend + Telegram mocked: python test_password_reset.py

 1. e-mail: link #reset=<token> -> /check does not consume it -> /confirm -> the old password fails, the old session
    ends, the new password signs in; the same link never works twice
 2. Telegram: /start reset and /reset -> the link in the chat (user's language, no preview) -> new password
 3. cooldown: ONLY after a letter really went out: a repeat within 15 minutes -> 429 reset_cooldown + retry_after +
    Retry-After; free again after 15 minutes; in the bot too; one cooldown per account for both channels.
    An unknown address -> 404 reset_not_found (KZ / RU / EN), no letter and NO cooldown (a typo costs no wait)
 4. link lifetime: invalid after 15 minutes; a forged / empty token -> the same 400 reset_link_bad
 5. the administrator «khalen» and Google-only accounts: 404 reset_not_found like an unknown address, no link anywhere,
    no cooldown
 6. account integrity: until /confirm the users row is not touched — the old password and session keep working
 7. Zero-PII: no address / chat id / token in clear in the DB, no address / token in the server output
 8. a weak new password -> 400, the link stays valid
 9. the session JWT still carries only sub / iat / exp / ep"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import base64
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
OUT = io.StringIO()                     # everything the server prints (Zero-Log check, scenario 7)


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

    with contextlib.redirect_stdout(OUT):
        await app.app(sc, receive, send)
    return out


LAST_HEADERS = {}


def call(method, path, body=None, cookie=None, headers=()):
    out = asyncio.run(_call(method, path, body, cookie, headers))
    LAST_HEADERS.clear()
    LAST_HEADERS.update(dict(out["headers"]))
    try:
        data = json.loads(out["body"]) if out["body"] else None
    except ValueError:
        data = out["body"]
    tok = next((v.split(";", 1)[0].split("=", 1)[1] for k, v in out["headers"]
                if k == "set-cookie" and v.startswith("khalen_token=")), None)
    return out["status"], data, tok


def bot(chat, text, lang="ru"):
    """The bot's answer to a message in a private chat: (text, the sendMessage payload)."""
    TG.clear()
    call("POST", "/api/telegram/webhook", {"update_id": 1, "message": {
        "message_id": 1, "date": 0, "text": text, "chat": {"id": chat, "type": "private"},
        "from": {"id": chat, "language_code": lang}}}, headers=HOOK)
    p = next((p for m, p in reversed(TG) if m == "sendMessage"), {})
    return p.get("text", ""), p


LINK_RE = re.compile(r"https://khalen-k\.com/#reset=([A-Za-z0-9_-]{32,64})")


def mail_token():
    m = LINK_RE.search(MAILS[-1]["text"])
    return m.group(1) if m else ""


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
        return dict(c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())


def login(name, password):
    st, _, tok = call("POST", "/api/login", {"username": name, "password": password})
    return st, tok


def me_ok(tok):
    return call("GET", "/api/me", cookie=tok)[0] == 200


def links():
    with app.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM password_reset_links")]


def cooldowns():
    with app.db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM password_reset_cooldowns")]


def db_dump():
    with app.db() as c:
        return json.dumps(links() + cooldowns() + [dict(r) for r in c.execute("SELECT * FROM users")])


def end_cooldowns():
    with app.db() as c:
        c.execute("UPDATE password_reset_cooldowns SET until = ?", (app._iso(app._utcnow() - app.dt.timedelta(seconds=1)),))


def request_email(addr):
    MAILS.clear()
    return call("POST", "/api/password/reset/email", {"email": addr})


def confirm(token, password):
    return call("POST", "/api/password/reset/confirm", {"token": token, "password": password})


OLD, NEW = "Old-pass-111", "New-pass-222"
SENT = {"sent": True, "retry_after": 900}

# ================================================================ 1 + 6. e-mail, full cycle and account integrity
uid = make_user("alice", OLD, "email", "alice@example.com")
st, old_tok = login("alice", OLD)
check("e-mail: the owner is signed in before the recovery", st == 200 and me_ok(old_tok))
before = user_row(uid)
st, data, _ = request_email("  Alice@Example.COM ")
check("e-mail: step 1 answers {sent: true, retry_after: 900}", st == 200 and data == SENT, (st, data))
check("e-mail: one e-mail with a #reset= link went to the normalised address",
      len(MAILS) == 1 and "alice@example.com" in json.dumps(MAILS[0]["to"]) and mail_token(), MAILS)
check("e-mail: the e-mail is trilingual and says 15 minutes, no List-Unsubscribe",
      all(x in MAILS[0]["text"] for x in ("действует 15 минут", "15 минут жарамды", "valid for 15 minutes"))
      and "List-Unsubscribe" not in json.dumps(MAILS[0].get("headers") or {}), MAILS[0])
token = mail_token()
st, data, _ = call("POST", "/api/password/reset/check", {"token": token})
check("e-mail: /check -> ok, the account name and the time left", st == 200 and data["username"] == "alice"
      and 0 < data["expires_in"] <= 900, (st, data))
check("e-mail: /check does NOT consume the link", len(links()) == 1)
call("POST", "/api/password/reset/check", {"token": token})
check("integrity: after the request and /check the users row is untouched", user_row(uid) == before)
check("integrity: the old session still works before /confirm", me_ok(old_tok))
check("integrity: the old password still signs in before /confirm", login("alice", OLD)[0] == 200)
check("integrity: the new password does not sign in yet", login("alice", NEW)[0] == 401)
st, data, _ = confirm("Z" * 43, NEW)
check("integrity: a forged token changes nothing", st == 400 and data.get("code") == "reset_link_bad"
      and user_row(uid) == before and me_ok(old_tok), (st, data))

st, data, new_tok = confirm(token, NEW)
check("e-mail: /confirm -> 200 and a fresh session", st == 200 and data["username"] == "alice" and new_tok, (st, data))
check("e-mail: the fresh session works", me_ok(new_tok))
check("e-mail: the OLD session is ended", not me_ok(old_tok))
check("e-mail: the old password no longer signs in", login("alice", OLD)[0] == 401)
st, tok2 = login("alice", NEW)
check("e-mail: the new password signs in", st == 200 and me_ok(tok2))
check("e-mail: session_epoch went up by one", user_row(uid)["session_epoch"] == before["session_epoch"] + 1)
check("e-mail: the confirmed contact hash is kept", user_row(uid)["verified_hash"] == before["verified_hash"])
check("e-mail: the link is consumed", links() == [])
st, data, _ = confirm(token, "Other-pass-333")
check("e-mail: the same link never works twice", st == 400 and data.get("code") == "reset_link_bad", (st, data))
st, data, _ = call("POST", "/api/password/reset/check", {"token": token})
check("e-mail: /check of a used link -> 400 reset_link_bad", st == 400 and data.get("code") == "reset_link_bad")

# ================================================================ 9. the JWT has no new fields
payload = json.loads(base64.urlsafe_b64decode(new_tok.split(".")[1] + "=="))
check("JWT: only sub / iat / exp / ep", set(payload) <= {"sub", "iat", "exp", "ep"} and payload["ep"] == 1, payload)

# ================================================================ 3. cooldown (e-mail)
st, data, _ = request_email("alice@example.com")
check("cooldown: a repeat within 15 minutes -> 429 reset_cooldown", st == 429 and data.get("code") == "reset_cooldown", (st, data))
check("cooldown: retry_after in 1..900 and the Retry-After header",
      0 < data["retry_after"] <= 900 and LAST_HEADERS.get("retry-after") == str(data["retry_after"]), (data, LAST_HEADERS))
check("cooldown: the message shows the time as mm:ss", re.search(r"\d\d:\d\d", data["detail"]), data)
check("cooldown: no e-mail was sent", MAILS == [])
n_cool = len(cooldowns())
check("cooldown: a sent letter started exactly two cooldowns (this e-mail + this account)", n_cool == 2, cooldowns())
r1 = request_email("nobody@example.com")
r2 = request_email("nobody@example.com")
check("not found: an UNKNOWN address -> 404 reset_not_found, every time (no 429)",
      r1[0] == r2[0] == 404 and r1[1].get("code") == r2[1].get("code") == "reset_not_found", (r1, r2))
check("not found: no letter and NO cooldown for an unknown address", MAILS == [] and len(cooldowns()) == n_cool, cooldowns())
for lang, word in (("ru", "Аккаунт с таким подтверждённым e-mail не найден"), ("kk", "аккаунт табылмады"),
                   ("en", "No account with this confirmed e-mail was found")):
    st, data, _ = call("POST", "/api/password/reset/email", {"email": "typo@example.com"}, headers=[("x-lang", lang)])
    check(f"not found ({lang}): the localised message, mentions Google", st == 404 and word in data["detail"]
          and "Google" in data["detail"], (st, data))
end_cooldowns()
st, data, _ = request_email("alice@example.com")
check("cooldown: after 15 minutes a new link can be sent", st == 200 and len(MAILS) == 1 and mail_token(), (st, data))
first = mail_token()
check("cooldown: one live link per account", len(links()) == 1)

# ================================================================ 4. link lifetime
with app.db() as c:
    c.execute("UPDATE password_reset_links SET expires_at = ?", (app._iso(app._utcnow() - app.dt.timedelta(seconds=1)),))
st, data, _ = call("POST", "/api/password/reset/check", {"token": first})
check("lifetime: /check of a link older than 15 minutes -> 400", st == 400 and data.get("code") == "reset_link_bad")
st, data, _ = confirm(first, "Other-pass-333")
check("lifetime: /confirm of an expired link -> 400, the password stays", st == 400 and login("alice", NEW)[0] == 200)
check("lifetime: RESET_TTL and RESET_COOLDOWN are 15 minutes",
      app.RESET_TTL.total_seconds() == 900 and app.RESET_COOLDOWN.total_seconds() == 900)
for bad in ("", "short", "A" * 43, "../../etc/passwd" + "a" * 30):
    st, data, _ = call("POST", "/api/password/reset/check", {"token": bad})
    check(f"lifetime: a forged / empty token ({bad[:6]!r}) -> 400 reset_link_bad",
          st == 400 and data.get("code") == "reset_link_bad", (st, data))

# ================================================================ 8. a weak password keeps the link valid
end_cooldowns()
request_email("alice@example.com")
tok3 = mail_token()
st, data, _ = confirm(tok3, "123")
check("weak password: -> 400, the link stays valid", st == 400 and len(links()) == 1
      and call("POST", "/api/password/reset/check", {"token": tok3})[0] == 200, (st, data))
st, data, _ = confirm(tok3, "alice")
check("weak password: equal to the login -> 400", st == 400 and len(links()) == 1, (st, data))

# ================================================================ 2. Telegram, full cycle
CHAT = 555001
uid_tg = make_user("bob", OLD, "telegram", str(CHAT))
st, bob_old = login("bob", OLD)
before = user_row(uid_tg)
text, payload = bot(CHAT, "/start reset", "kk")
m = LINK_RE.search(text)
check("telegram: /start reset sends a one-time link in the user's language (kk)",
      m and "Құпиясөзді ауыстыру сілтемесі" in text, text)
check("telegram: the link message has no web page preview", payload.get("disable_web_page_preview") is True, payload)
tg_token = m.group(1) if m else ""
check("integrity: telegram — users untouched, the old session works before /confirm",
      user_row(uid_tg) == before and me_ok(bob_old) and login("bob", OLD)[0] == 200)
text, _ = bot(CHAT, "/reset", "ru")
check("telegram: /reset within 15 minutes -> «wait mm:ss» (ru), no new link",
      "Новую можно запросить через" in text and re.search(r"\d\d:\d\d", text) and not LINK_RE.search(text), text)
st, data, bob_new = confirm(tg_token, NEW)
check("telegram: link + new password -> 200", st == 200 and data["username"] == "bob", (st, data))
check("telegram: old session ended, old password fails, new one works",
      not me_ok(bob_old) and me_ok(bob_new) and login("bob", OLD)[0] == 401 and login("bob", NEW)[0] == 200)
end_cooldowns()
text, _ = bot(CHAT, "/reset", "en")
check("telegram: /reset after the cooldown sends a link (en)", LINK_RE.search(text) and "valid for 15 minutes" in text, text)
text, _ = bot(999999, "/reset", "en")
check("telegram: an unknown chat gets «not confirmed», no link", "not confirmed" in text and not LINK_RE.search(text), text)
text, _ = bot(CHAT, "/start reset_" + "A" * 32, "ru")
check("telegram: an old v1 link /start reset_<token> -> «outdated, use /reset»", "устарела" in text and "/reset" in text, text)
# one cooldown per account for both channels
end_cooldowns()
text, _ = bot(CHAT, "/reset", "ru")       # bob: a link by Telegram ...
with app.db() as c:                       # ... then bob switches his confirmed contact to e-mail (as if re-confirmed)
    c.execute("UPDATE users SET verified_channel = 'email', verified_hash = ? WHERE id = ?",
              (app.contact_hash("email", "bob@example.com"), uid_tg))
st, data, _ = request_email("bob@example.com")
check("cooldown: the account cooldown is shared by both channels (no e-mail right after a Telegram link)",
      st == 429 and data.get("code") == "reset_cooldown" and 0 < data["retry_after"] <= 900 and MAILS == [], (st, data, MAILS))

# ================================================================ 5. administrator and Google-only accounts
ADMIN_PW = "Admin-pass-123"
admin_id = make_user("khalen", ADMIN_PW, "email", "owner@example.com", admin=True)
admin_before = user_row(admin_id)
r_admin = request_email("owner@example.com")
mails_admin = list(MAILS)
r_unknown = request_email("nobody2@example.com")
check("admin: 404 reset_not_found like an unknown address", r_admin[0] == r_unknown[0] == 404
      and r_admin[1].get("code") == r_unknown[1].get("code") == "reset_not_found", (r_admin, r_unknown))
check("admin: no cooldown for the administrator's e-mail",
      app._cooldown_key("email", app.contact_hash("email", "owner@example.com")) not in [c["key_hash"] for c in cooldowns()])
check("admin: no e-mail, no link for the administrator", mails_admin == [] and all(l["user_id"] != admin_id for l in links()))
with app.db() as c:            # even a link forced into the DB for the admin is refused
    forged = "F" * 43
    c.execute("INSERT INTO password_reset_links (token_hash, user_id, channel, created_at, expires_at) VALUES (?,?,?,?,?)",
              (app._reset_token_hash(forged), admin_id, "email", app._iso(app._utcnow()), app._iso(app._utcnow() + app.RESET_TTL)))
check("admin: /check of a link for the admin -> 400", call("POST", "/api/password/reset/check", {"token": forged})[0] == 400)
st, data, _ = confirm(forged, NEW)
check("admin: /confirm for the admin -> 400, the admin row untouched", st == 400 and user_row(admin_id) == admin_before, (st, data))
check("admin: the admin password still works", login("khalen", ADMIN_PW)[0] == 200)
with app.db() as c:
    c.execute("UPDATE users SET verified_channel = 'telegram', verified_hash = ? WHERE id = ?", (app.contact_hash("telegram", "777"), admin_id))
text, _ = bot(777, "/reset", "ru")
check("admin: the bot sends no link to the admin's chat", not LINK_RE.search(text) and "не подтверждён" in text, text)
check("admin: login «khalen» is protected by name too", app.is_protected_account({"username_lc": "khalen", "is_admin": 0}) is True)
with app.db() as c:
    gid = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, created_at, "
                    "contact_verified, verified_channel, verified_hash) VALUES ('gina','gina','google:x',0,?,?,1,'email',?)",
                    (app._today(), app._iso(app._utcnow()), app.contact_hash("email", "gina@example.com"))).lastrowid
st, data, _ = request_email("gina@example.com")
check("google-only account: 404 reset_not_found, no e-mail, no cooldown", st == 404 and data.get("code") == "reset_not_found"
      and MAILS == [] and app._cooldown_key("email", app.contact_hash("email", "gina@example.com"))
      not in [c["key_hash"] for c in cooldowns()], (st, data))
with app.db() as c:
    c.execute("UPDATE users SET verified_channel = 'telegram', verified_hash = ? WHERE id = ?", (app.contact_hash("telegram", "888"), gid))
text, _ = bot(888, "/reset", "en")
check("google-only account: the bot sends no link", not LINK_RE.search(text), text)

# ================================================================ 7. Zero-PII
dump = db_dump()
check("Zero-PII: no e-mail address in the DB tables", not re.search(r"[a-z0-9]+@example\.com", dump), dump[:200])
check("Zero-PII: no Telegram chat id in the DB tables", str(CHAT) not in dump and '"777"' not in dump)
check("Zero-PII: no reset token in clear in the DB", all(t and t not in dump for t in (token, first, tok3, tg_token)))
with app.db() as c:
    tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
check("Zero-PII: the old v1 table is gone", "password_resets" not in tables, tables)
log = OUT.getvalue()
check("Zero-Log: the server output has no address and no token",
      "@example.com" not in log and all(t not in log for t in (token, first, tok3, tg_token)) and str(CHAT) not in log, log[-500:])
check("Zero-Log: the server output names only the channel", "password-reset: done email" in log and "password-reset: done telegram" in log)
# the hourly cleanup removes expired links and cooldowns
with app.db() as c:
    past = app._iso(app._utcnow() - app.dt.timedelta(seconds=1))
    c.execute("UPDATE password_reset_links SET expires_at = ?", (past,))
    c.execute("UPDATE password_reset_cooldowns SET until = ?", (past,))
with contextlib.redirect_stdout(OUT):
    app.sos_cleanup()
check("cleanup: expired links and cooldowns are deleted", links() == [] and cooldowns() == [])

print()
print("ALL OK" if not fails else f"FAILED: {len(fails)}")
raise SystemExit(1 if fails else 0)
