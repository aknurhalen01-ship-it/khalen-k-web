"""Blocking accounts by the administrator (without deleting anything) and the paginated «Manage accounts» list.
Real ASGI app, throw-away DB, Resend + Telegram mocked: python test_admin_ban.py

 1. ban: reason stored, is_banned / banned_at, an admin_actions('ban') row
 2. every session of the blocked user ends at once (session_epoch + 1)
 3. password sign-in: a wrong password -> the usual 401; the right one -> 403 account_banned with the reason and the
    date in the UI language (KZ / RU / EN), no cookie
 4. Google sign-in: a blocked account -> redirect auth=google_banned, no session, no reason in the URL
 5. «khalen» and self-blocking -> 403 ban_protected (by the admin flag and by the login)
 6. password recovery: e-mail -> the same 200 and cooldown as a normal account on the site, a plain-text ban_email with the
    reason and the appeal link instead of a reset link (the address is not stored); a link issued before the ban is
    deleted; the bot /reset -> the reason and the appeal contact, no link
 7. a session that survived somehow -> 403 account_banned on the feed, SOS, the chat, the AI analyzer, /api/me
 8. nothing is deleted: the blocked user's stories and chat messages stay
 9. unban: flag and reason cleared, admin_actions('unban'), sign-in works again; unban of an active one -> 409
10. pagination and filters: 60 accounts -> 3 pages of 25, counts, status filters, search by a nickname part / ID,
    «%» and «_» are literal, limit clamped to 10..50, a bad status -> 400
11. the reason is anonymised (IIN / phone / e-mail) in the DB, the answer and the log; < 3 or > 300 characters -> 400
12. access: a normal user -> 403 admin_only, no session -> 401
13. Zero-Log: the server output has only «admin: ban» / «admin: unban» — no login, number or reason
14. the legacy GET /api/admin/users still answers (backward compatibility), «ME» summary counts banned accounts"""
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


ADMIN_PW = "Admin-pass-123"
admin_id = make_user("khalen", ADMIN_PW, admin=True)
st, _, ADM = login("khalen", ADMIN_PW)
check("setup: the administrator is signed in", st == 200 and ADM)

PW = "User-pass-111"
bob = make_user("bob", PW, "email", "bob@example.com")
st, _, bob_tok = login("bob", PW)
check("setup: bob is signed in", st == 200 and call("GET", "/api/me", cookie=bob_tok)[0] == 200)
# bob's data that must survive the ban
with app.db() as c:
    c.execute("INSERT INTO victories (user_id, title, before_text, after_text, tags, created_at, is_demo) VALUES (?,?,?,?,?,?,0)",
              (bob, "Победа Боба", "до " * 5, "после " * 5, "", app._iso(app._utcnow())))
    c.execute("INSERT INTO support_messages (user_id, sender_role, body, is_read, created_at) VALUES (?, 'user', ?, 0, ?)",
              (bob, "Здравствуйте", app._iso(app._utcnow())))
# a live password-reset link issued BEFORE the ban
MAILS.clear()
call("POST", "/api/password/reset/email", {"email": "bob@example.com"})
with app.db() as c:
    links_before = c.execute("SELECT COUNT(*) FROM password_reset_links WHERE user_id = ?", (bob,)).fetchone()[0]
check("setup: bob has a live reset link before the ban", links_before == 1 and len(MAILS) == 1)
ep_before = row(bob)["session_epoch"]

# ================================================================ 11. reason length and anonymisation
st, data, _ = ban(bob, "ok", ADM)
check("reason: shorter than 3 characters -> 400 ban_reason_len", st == 400 and data.get("code") == "ban_reason_len", (st, data))
st, data, _ = ban(bob, "x" * 301, ADM)
check("reason: longer than 300 characters -> 400 ban_reason_len", st == 400 and data.get("code") == "ban_reason_len", (st, data))
check("reason: a refused request changed nothing", row(bob)["is_banned"] == 0 and actions(bob) == [])

# ================================================================ 1. ban
REASON = "Спам в ленте, ИИН 900101300123, тел +7 701 123 45 67, почта ivan@mail.kz"
st, item, _ = ban(bob, REASON, ADM)
r = row(bob)
check("ban: 200 and the updated account", st == 200 and item["id"] == bob and item["is_banned"] is True, (st, item))
check("ban: is_banned = 1 and banned_at set", r["is_banned"] == 1 and r["banned_at"])
check("ban: an admin_actions('ban') row", [a["action"] for a in actions(bob)] == ["ban"])
for where, text in (("DB", r["ban_reason"]), ("answer", item["ban_reason"]), ("log", actions(bob)[0]["reason"])):
    check(f"anonymisation ({where}): no IIN, phone or e-mail left",
          "900101300123" not in text and "701 123 45 67" not in text and "ivan@mail.kz" not in text
          and "[EMAIL_СКРЫТО]" in text and "Спам в ленте" in text, text)

# ================================================================ 2. every session ends
check("sessions: session_epoch + 1", r["session_epoch"] == ep_before + 1)
st, data, _ = call("GET", "/api/me", cookie=bob_tok)
check("sessions: the old cookie no longer works (401)", st == 401, (st, data))

# ================================================================ 3. password sign-in
st, data, tok = login("bob", "Wrong-pass-000")
check("sign-in: a wrong password -> the usual 401 bad_credentials (a ban is not revealed)",
      st == 401 and data["detail"] == MESSAGES["bad_credentials"]["ru"] and tok is None, (st, data))
date = app._ban_date(r["banned_at"])
for lang, word in (("ru", "khalen заблокировал ваш аккаунт. Причина"), ("kk", "khalen сіздің аккаунтыңызды бұғаттады. Себебі"),
                   ("en", "khalen blocked your account. Reason")):
    st, data, tok = login("bob", PW, lang)
    check(f"sign-in ({lang}): the right password -> 403 account_banned with the reason and the date, no cookie",
          st == 403 and data.get("code") == "account_banned" and word in data["detail"]
          and "Спам в ленте" in data["detail"] and date in data["detail"] and "t.me/khalen_kk" in data["detail"]
          and tok is None, (st, data))

# ================================================================ 4. Google
gid = make_user("gina", "x")
with app.db() as c:
    c.execute("UPDATE users SET password_hash = 'google:x', google_sub_hash = ? WHERE id = ?", (app.google_sub_hash("sub-gina"), gid))
ban(gid, "Нарушение правил", ADM)


class _Resp:
    def __init__(self, body):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


app.GOOGLE_ENABLED = True
real_urlopen, real_claims = app.urllib.request.urlopen, app.check_google_claims
app.urllib.request.urlopen = lambda req, timeout=10: _Resp(json.dumps({"id_token": jwt.encode({"sub": "s"}, "k" * 32)}).encode())
app.check_google_claims = lambda claims, nonce: "sub-gina"
st, data, tok = call("GET", "/api/auth/google/callback?code=c&state=s1", headers=[("cookie", f"{app.OAUTH_COOKIE}=s1.n1.v1")])
loc = HDR.get("location", "")
check("google: a blocked account -> 303 to auth=google_banned, no session",
      st == 303 and "auth=google_banned" in loc and tok is None, (st, loc, tok))
check("google: the reason is NOT in the URL", "Нарушение" not in loc and "%D0" not in loc, loc)
app.check_google_claims = lambda claims, nonce: "sub-new-person"
st, data, tok = call("GET", "/api/auth/google/callback?code=c&state=s2", headers=[("cookie", f"{app.OAUTH_COOKIE}=s2.n2.v2")])
check("google: a normal account still signs in", st == 303 and "auth=google_new" in HDR.get("location", "") and tok, (st, HDR))
app.urllib.request.urlopen, app.check_google_claims = real_urlopen, real_claims

# ================================================================ 5. «khalen» and self-blocking
st, data, _ = ban(admin_id, "Попытка", ADM)
check("protected: banning the administrator (and self) -> 403 ban_protected", st == 403 and data.get("code") == "ban_protected", (st, data))
check("protected: by the login too (is_protected_account)", app.is_protected_account({"username_lc": "khalen", "is_admin": 0}))
check("protected: the admin row untouched", row(admin_id)["is_banned"] == 0 and call("GET", "/api/me", cookie=ADM)[0] == 200)

# ================================================================ 6. password recovery
with app.db() as c:
    links_after = c.execute("SELECT COUNT(*) FROM password_reset_links WHERE user_id = ?", (bob,)).fetchone()[0]
check("recovery: the link issued before the ban was deleted", links_after == 0)
with app.db() as c:
    c.execute("DELETE FROM password_reset_cooldowns")
MAILS.clear()
st, data, _ = call("POST", "/api/password/reset/email", {"email": "bob@example.com"})
ban_mails = list(MAILS)
MAILS.clear()
st2, data2, _ = call("POST", "/api/password/reset/email", {"email": "unknown-x@example.com"})
check("recovery: a blocked e-mail gets the same 200 + cooldown as a normal account (the site does not reveal the ban)",
      (st, data) == (200, {"sent": True, "retry_after": 900})
      and call("POST", "/api/password/reset/email", {"email": "bob@example.com"})[1].get("code") == "reset_cooldown", (st, data))
check("recovery: an unknown e-mail -> 404 reset_not_found, no letter", st2 == 404 and data2.get("code") == "reset_not_found"
      and MAILS == [], (st2, data2))
with app.db() as c:
    check("recovery: no link for the blocked account", c.execute(
        "SELECT COUNT(*) FROM password_reset_links WHERE user_id = ?", (bob,)).fetchone()[0] == 0)
m = ban_mails[0] if len(ban_mails) == 1 else {}
body = m.get("text", "")
check("ban_email: exactly one letter to the address that asked", len(ban_mails) == 1 and m.get("to") == ["bob@example.com"], ban_mails)
check("ban_email: plain text only — no HTML, no List-Unsubscribe", "html" not in m and "headers" not in m, list(m))
check("ban_email: the anonymised reason and the appeal link in RU / KZ / EN, no reset link",
      "Спам в ленте" in body and "[EMAIL_СКРЫТО]" in body and "900101300123" not in body
      and body.count("https://t.me/khalen_kk") == 3 and "khalen заблокировал ваш аккаунт на khalen-k.com." in body
      and "khalen сіздің khalen-k.com аккаунтыңызды бұғаттады." in body and "администратор" not in body
      and "khalen blocked your account on khalen-k.com." in body and "#reset=" not in body, body)
check("ban_email: the no-reply footer", mailer._noreply() in body)
check("ban_email: the address is not stored anywhere in the DB",
      all(b"bob@example.com" not in open(f, "rb").read()
          for f in (os.environ["KHALEN_DB"], os.environ["KHALEN_DB"] + "-wal") if os.path.exists(f)))
with app.db() as c:                       # the e-mail cooldown ends; the per-account one still holds the next notice
    c.execute("DELETE FROM password_reset_cooldowns WHERE key_hash = ?",
              (app._cooldown_key("email", app.contact_hash("email", "bob@example.com")),))
MAILS.clear()
call("POST", "/api/password/reset/email", {"email": "bob@example.com"})
check("ban_email: at most one notice per account per 15 minutes", MAILS == [], MAILS)
tg = make_user("tina", PW, "telegram", "424242")
ban(tg, "Оскорбления <в чате>", ADM)
for lang, word in (("ru", "khalen заблокировал ваш аккаунт"), ("kk", "khalen сіздің аккаунтыңызды бұғаттады"),
                   ("en", "khalen blocked your account")):
    text = bot(424242, "/reset", lang)
    check(f"recovery: the bot /reset ({lang}) sends the reason and the appeal contact, no link",
          word in text and "Оскорбления &lt;в чате&gt;" in text and "https://t.me/khalen_kk" in text
          and "#reset=" not in text, text)
text = bot(777000, "/reset")
check("recovery: a chat with no account gets no reason", "Оскорбления" not in text and "Спам" not in text, text)

# ================================================================ 7. a surviving session is refused everywhere
with app.db() as c:                       # simulate a session that survived: put the epoch back
    c.execute("UPDATE users SET session_epoch = session_epoch - 1 WHERE id = ?", (bob,))
for method, path in (("GET", "/api/me"), ("POST", "/api/victories"), ("POST", "/api/sos"),
                     ("POST", "/api/support/messages"), ("POST", "/api/lawyer/analyze")):
    st, data, _ = call(method, path, {} if method == "POST" else None, cookie=bob_tok)
    check(f"closed: {method} {path} -> 403 account_banned", st == 403 and data.get("code") == "account_banned", (st, data))
with app.db() as c:
    c.execute("UPDATE users SET session_epoch = session_epoch + 1 WHERE id = ?", (bob,))

# ================================================================ 8. nothing is deleted
with app.db() as c:
    check("data kept: the blocked user's story and chat message stay",
          c.execute("SELECT COUNT(*) FROM victories WHERE user_id = ?", (bob,)).fetchone()[0] == 1
          and c.execute("SELECT COUNT(*) FROM support_messages WHERE user_id = ?", (bob,)).fetchone()[0] == 1
          and c.execute("SELECT COUNT(*) FROM users WHERE id = ?", (bob,)).fetchone()[0] == 1)

# ================================================================ 9. unban
st, item, _ = call("POST", f"/api/admin/accounts/{bob}/unban", {}, cookie=ADM)
r = row(bob)
check("unban: 200, flag / reason / date cleared", st == 200 and item["is_banned"] is False
      and r["is_banned"] == 0 and r["ban_reason"] is None and r["banned_at"] is None, (st, item))
check("unban: admin_actions ban -> unban", [a["action"] for a in actions(bob)] == ["ban", "unban"])
st, data, tok = login("bob", PW)
check("unban: the password signs in again", st == 200 and tok and call("GET", "/api/me", cookie=tok)[0] == 200, (st, data))
st, data, _ = call("POST", f"/api/admin/accounts/{bob}/unban", {}, cookie=ADM)
check("unban: an active account -> 409 not_banned", st == 409 and data.get("code") == "not_banned", (st, data))
check("unban / ban: an unknown account -> 404", call("POST", "/api/admin/accounts/999999/ban", {"reason": "abc"}, cookie=ADM)[0] == 404
      and call("POST", "/api/admin/accounts/999999/unban", {}, cookie=ADM)[0] == 404)
check("history: the account row carries its last actions, newest first",
      [a["action"] for a in item["actions"]] == ["unban", "ban"], item["actions"])

# ================================================================ 10. pagination and filters
with app.db() as c:
    for i in range(54):
        c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, created_at) "
                  "VALUES (?,?,?,0,?,?)", (f"user_{i:02d}", f"user_{i:02d}", "$2b$04$x", app._today(), app._iso(app._utcnow())))
    c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, created_at) "
              "VALUES ('pct%name','pct%name','$2b$04$x',0,?,?)", (app._today(), app._iso(app._utcnow())))
    total = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    banned = c.execute("SELECT COUNT(*) FROM users WHERE is_banned = 1").fetchone()[0]
st, d, _ = call("GET", "/api/admin/accounts?page=1&limit=25", cookie=ADM)
check("pages: 25 per page, total / pages / counts", st == 200 and len(d["items"]) == 25 and d["total"] == total
      and d["pages"] == -(-total // 25) and d["counts"] == {"all": total, "active": total - banned, "banned": banned}, (st, d.get("counts")))
check("pages: newest first", [x["id"] for x in d["items"]] == sorted([x["id"] for x in d["items"]], reverse=True))
st, d3, _ = call("GET", f"/api/admin/accounts?page={d['pages']}&limit=25", cookie=ADM)
check("pages: the last page holds the rest", len(d3["items"]) == total - 25 * (d["pages"] - 1))
st, d9, _ = call("GET", "/api/admin/accounts?page=999&limit=25", cookie=ADM)
check("pages: a page past the end -> the last page", d9["page"] == d["pages"])
ids = {x["id"] for x in d["items"]} | {x["id"] for x in d3["items"]}
check("pages: no row on two pages", len(ids) == len(d["items"]) + len(d3["items"]))
st, db_, _ = call("GET", "/api/admin/accounts?status=banned", cookie=ADM)
check("filter: banned -> only blocked accounts", st == 200 and db_["total"] == banned
      and all(x["is_banned"] for x in db_["items"]) and {x["id"] for x in db_["items"]} == {gid, tg}, db_)
st, da, _ = call("GET", "/api/admin/accounts?status=active&limit=50", cookie=ADM)
check("filter: active -> no blocked account", all(not x["is_banned"] for x in da["items"]) and da["total"] == total - banned)
st, ds, _ = call("GET", "/api/admin/accounts?q=USER_1", cookie=ADM)
check("search: a part of the nickname, case-insensitive", st == 200 and ds["total"] == 10
      and all(x["username"].startswith("user_1") for x in ds["items"]), ds["total"])
st, di, _ = call("GET", f"/api/admin/accounts?q={bob}", cookie=ADM)
check("search: by the exact ID", any(x["id"] == bob for x in di["items"]))
st, dp, _ = call("GET", "/api/admin/accounts?q=%25", cookie=ADM)
check("search: «%» is literal (only «pct%name»)", dp["total"] == 1 and dp["items"][0]["username"] == "pct%name", dp["total"])
st, du, _ = call("GET", "/api/admin/accounts?q=r_0", cookie=ADM)
check("search: «_» is literal", du["total"] == 10, du["total"])
st, dl, _ = call("GET", "/api/admin/accounts?limit=1000", cookie=ADM)
check("limit: clamped to 50", dl["limit"] == 50 and len(dl["items"]) == 50)
st, dl, _ = call("GET", "/api/admin/accounts?limit=1", cookie=ADM)
check("limit: clamped to 10", dl["limit"] == 10 and len(dl["items"]) == 10)
st, data, _ = call("GET", "/api/admin/accounts?status=evil", cookie=ADM)
check("filter: a bad status -> 400 bad_status", st == 400 and data.get("code") == "bad_status", (st, data))
x = next(i for i in d["items"] if i["id"] == admin_id) if any(i["id"] == admin_id for i in d["items"]) else \
    next(i for i in call("GET", f"/api/admin/accounts?q={admin_id}", cookie=ADM)[1]["items"] if i["id"] == admin_id)
check("list: the administrator row is protected (no ban button)", x["protected"] is True and x["is_admin"] is True)
check("list: no contact data in the answer", "verified_hash" not in json.dumps(d) and "@" not in json.dumps(d["items"]))
check("list: channel email / telegram / google", {i["channel"] for i in call("GET", f"/api/admin/accounts?q={tg}", cookie=ADM)[1]["items"]
                                                    if i["id"] == tg} == {"telegram"}
      and {i["channel"] for i in call("GET", f"/api/admin/accounts?q={gid}", cookie=ADM)[1]["items"] if i["id"] == gid} == {"google"})

# ================================================================ 12. access
st, _, user_tok = login("bob", PW)
for method, path in (("GET", "/api/admin/accounts"), ("POST", f"/api/admin/accounts/{tg}/ban"),
                     ("POST", f"/api/admin/accounts/{tg}/unban")):
    body = {"reason": "abc"} if method == "POST" else None
    st, data, _ = call(method, path, body, cookie=user_tok)
    check(f"access: a normal user -> 403 on {method} {path.split('/')[-1]}", st == 403, (st, data))
    st, data, _ = call(method, path, body)
    check(f"access: no session -> 401 on {method} {path.split('/')[-1]}", st == 401, (st, data))

# ================================================================ 14. legacy list and the «ME» summary
st, legacy, _ = call("GET", "/api/admin/users", cookie=ADM)
check("legacy: GET /api/admin/users still answers the full array", st == 200 and isinstance(legacy, list) and len(legacy) == total)
st, stats, _ = call("GET", "/api/admin/stats", cookie=ADM)
check("summary: /api/admin/stats counts blocked accounts", stats["users_banned"] == banned and stats["users_total"] == total)

# ================================================================ 13. Zero-Log
log = OUT.getvalue()
check("Zero-Log: «admin: ban» / «admin: unban» only", "admin: ban" in log and "admin: unban" in log)
check("Zero-Log: no login, reason or contact in the server output",
      "Спам" not in log and "Оскорбления" not in log and "bob@example.com" not in log and "ivan@mail.kz" not in log
      and not re.search(r"admin: (un)?ban \S", log), log[-400:])

print()
print("ALL OK" if not fails else f"FAILED: {len(fails)}")
raise SystemExit(1 if fails else 0)
