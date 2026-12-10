"""Sign-up only with a confirmed contact ((current consent version)), the single mail sender, administrator invitations and
NO conflict between accounts and the SOS mailing registry. Real ASGI app, throw-away DB, Resend + Telegram
mocked: python test_register.py

 * /api/register without an e-mail / Telegram confirmation creates NO account
 * e-mail code / Telegram bot -> the account is created already confirmed (verified_hash, HMAC only),
   «1 contact = 1 account» — checked against USERS ONLY
 * an address added by the administrator to sos_volunteers never blocks the sign-up; the new account gets
   the right to close alerts at once
 * every e-mail is sent from «Khalen K <admin@khalen-k.com>»; the admin invitation is the warm personal
   template with a one-click unsubscribe; no doubled bot name in the interface"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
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
                   "GEOIP_PATH": "/nonexistent.mmdb", "GEMINI_API_KEY": "", "TELEGRAM_BOT_TOKEN": "123456:TEST",
                   "TELEGRAM_BOT_USERNAME": "khalen_sos_bot", "TELEGRAM_WEBHOOK_SECRET": "hook-secret"})
os.environ.pop("RESEND_FROM", None)
os.environ.pop("RESEND_FROM_EMAIL", None)
import bcrypt  # noqa: E402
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
        return httpx.Response(200, json={"id": "m"})
    TG.append((request.url.path.rsplit("/", 1)[-1], body))
    if str(body.get("chat_id")) in TG_BLOCKED:          # the user has blocked the bot in Telegram
        return httpx.Response(403, json={"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"})
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})


TG_BLOCKED = set()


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


def ru(key, **kw):
    return MESSAGES[key]["ru"].format(**kw)


def last_code():
    return re.search(r"Khalen K: (\d{6})", MAILS[-1]["text"]).group(1)


def bot_start(chat, text):
    TG.clear()
    call("POST", "/api/telegram/webhook", {"update_id": 1, "message": {"message_id": 1, "date": 0, "text": text,
                                                                       "chat": {"id": chat, "type": "private"}, "from": {"id": chat}}},
         headers=HOOK)
    return next((p.get("text", "") for m, p in reversed(TG) if m == "sendMessage"), "")


def users_count():
    with app.db() as c:
        return c.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def jpeg():
    b = io.BytesIO(); Image.new("RGB", (80, 60), (20, 160, 90)).save(b, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


PW = "Str0ng-pass"
with app.db() as c:                       # the administrator (as /root/set-admin-password.sh creates it)
    admin_id = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                         "created_at, is_admin) VALUES ('khalen','khalen',?,0,?,?,1)",
                         (bcrypt.hashpw(b"Admin-pass-123", bcrypt.gensalt(4)).decode(), app._today(),
                          app._iso(app._utcnow()))).lastrowid
app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
t_admin = app._issue_token(app.Response(), admin_id)

# ---------------------------------------------------------------- 1. no account without a confirmed contact
n0 = users_count()
s, d, tok = call("POST", "/api/register", {"username": "anna_k", "password": PW, "consent": True})
check("sign-up without choosing e-mail / Telegram -> 400 contact_required, no account, no cookie",
      s == 400 and d.get("code") == "contact_required" and d["detail"] == ru("reg_contact_required") and tok is None
      and users_count() == n0, (s, d))
s, d, tok = call("POST", "/api/register", {"username": "anna_k", "password": PW, "consent": False, "channel": "email", "email": "anna@mail.kz"})
check("sign-up without consent -> 400", s == 400 and users_count() == n0, (s, d))
MAILS.clear()
s, d, tok = call("POST", "/api/register", {"username": "anna_k", "password": PW, "consent": True, "channel": "email", "email": "Anna@Mail.KZ"})
reg_anna = d.get("reg_token")
check("step 1 (e-mail): 202 pending, a code e-mail goes out, still NO account and NO session",
      s == 202 and d["channel"] == "email" and reg_anna and len(MAILS) == 1 and tok is None and users_count() == n0, (s, d))
check("the code e-mail comes from «Khalen K <admin@khalen-k.com>»", MAILS[-1]["from"] == "Khalen K <admin@khalen-k.com>", MAILS[-1]["from"])
s, d, tok = call("POST", "/api/login", {"username": "anna_k", "password": PW})
check("a pending sign-up cannot sign in (the account does not exist yet)", s == 401, (s, d))
with app.db() as c:
    pend = dict(c.execute("SELECT * FROM pending_registrations WHERE username_lc = 'anna_k'").fetchone())
check("pending buffer: TTL 15 min, bcrypt + HMAC hashes only — the e-mail itself is not stored",
      "anna@mail.kz" not in json.dumps(pend).lower() and pend["password_hash"].startswith("$2")
      and re.fullmatch(r"[0-9a-f]{64}", pend["contact_hash"]) and pend["contact_hash"] == app.contact_hash("email", "anna@mail.kz")
      and (app.dt.datetime.fromisoformat(pend["expires_at"]) - app.dt.datetime.fromisoformat(pend["created_at"])).total_seconds() == 900, pend)
s, d, tok = call("POST", "/api/register/confirm", {"reg_token": reg_anna, "code": "000000" if last_code() != "000000" else "111111"})
check("wrong code -> 400, no account", s == 400 and d["detail"] == ru("verify_wrong") and users_count() == n0, (s, d))
s, d, tok_anna = call("POST", "/api/register/confirm", {"reg_token": reg_anna, "code": last_code()})
check("right code -> 201: the account is created AND signed in", s == 201 and tok_anna and users_count() == n0 + 1, (s, d))
with app.db() as c:
    row = dict(c.execute("SELECT * FROM users WHERE username_lc = 'anna_k'").fetchone())
    left = c.execute("SELECT COUNT(*) FROM pending_registrations WHERE username_lc = 'anna_k'").fetchone()[0]
check("…created already confirmed: contact_verified=1, channel e-mail, verified_hash = HMAC(normalised e-mail)",
      row["contact_verified"] == 1 and row["verified_channel"] == "email"
      and row["verified_hash"] == app.contact_hash("email", "anna@mail.kz"), row)
check("…the open e-mail is NOT in users; the pending record is gone",
      "anna@mail.kz" not in json.dumps(row).lower() and left == 0, row)
me = call("GET", "/api/me", None, tok_anna)[1]
check("…/api/me: confirmed, current consent (current consent version)", me["contact_verified"] and me["consent_current"]
      and me["consent_version"] == app.CONSENT_VERSION, me)

# 1 contact = 1 account
MAILS.clear()
s, d, tok = call("POST", "/api/register", {"username": "anna_two", "password": PW, "consent": True, "channel": "email", "email": "anna@mail.kz "})
check("a second account on the same e-mail (other case / spaces) -> 409 at step 1, no code e-mail",
      s == 409 and d["detail"] == ru("contact_taken_email") and not MAILS, (s, d))
s, d, tok = call("POST", "/api/register", {"username": "ANNA_K", "password": PW, "consent": True, "channel": "email", "email": "x1@mail.kz"})
check("the nickname of an existing account -> 409", s == 409 and d["detail"] == ru("nick_taken"), (s, d))

# the same nickname waiting for someone else's confirmation
s, d, _ = call("POST", "/api/register", {"username": "bolat_q", "password": PW, "consent": True, "channel": "email", "email": "b1@mail.kz"})
s2, d2, _ = call("POST", "/api/register", {"username": "BOLAT_Q", "password": "Other-pass-9", "consent": True, "channel": "email", "email": "b2@mail.kz"})
check("a nickname pending for another person (different password) -> 409", s == 202 and s2 == 409, (s, s2, d2))
s3, d3, _ = call("POST", "/api/register", {"username": "bolat_q", "password": PW, "consent": True, "channel": "email", "email": "b3@mail.kz"})
check("…the same person (same password) may restart the sign-up", s3 == 202 and d3["reg_token"] != d["reg_token"], (s3, d3))
s, d, _ = call("POST", "/api/register/confirm", {"reg_token": d["reg_token"], "code": "123456"})
check("…the replaced (old) token no longer works", s == 400 and d["detail"] == ru("verify_expired"), (s, d))
for _ in range(app.CODE_TRIES):
    call("POST", "/api/register/confirm", {"reg_token": d3["reg_token"], "code": "999999"})
s, d, _ = call("POST", "/api/register/confirm", {"reg_token": d3["reg_token"], "code": last_code()})
check(f"brute force: after {app.CODE_TRIES} wrong codes even the right one is refused (429)", s == 429, (s, d))
with app.db() as c:
    c.execute("UPDATE pending_registrations SET expires_at = ? WHERE username_lc = 'bolat_q'", (app._iso(app._utcnow()),))
s, d, _ = call("POST", "/api/register/confirm", {"reg_token": d3["reg_token"], "code": last_code()})
check("expired sign-up (15 min) -> 400 «code expired»", s == 400 and d["detail"] == ru("verify_expired"), (s, d))
app.sos_cleanup()
with app.db() as c:
    check("cleanup removes expired sign-ups", c.execute("SELECT COUNT(*) FROM pending_registrations WHERE username_lc = 'bolat_q'").fetchone()[0] == 0)

# ---------------------------------------------------------------- 2. Telegram sign-up
s, d, tok = call("POST", "/api/register", {"username": "tg_user1", "password": PW, "consent": True, "channel": "telegram"})
reg_tg, link = d.get("reg_token"), (d.get("url") or "")
check("step 1 (Telegram): 202 + one-time link to the official bot t.me/khalen_sos_bot?start=reg_…",
      s == 202 and link.startswith("https://t.me/khalen_sos_bot?start=reg_") and tok is None, (s, d))
s, d, _ = call("POST", "/api/register/status", {"reg_token": reg_tg})
check("status before the bot -> 202 pending, no account", s == 202 and d == {"pending": True} and users_count() == n0 + 1, (s, d))
reply = bot_start(424242, "/start " + link.split("start=")[1])
check("bot: «Telegram confirmed — go back to the website» (3 languages)",
      "Telegram подтверждён" in reply and "Telegram расталды" in reply and "Telegram confirmed" in reply, reply)
s, d, tok_tg = call("POST", "/api/register/status", {"reg_token": reg_tg})
check("status after the bot -> 201: account created confirmed + signed in", s == 201 and tok_tg and d["verified_channel"] == "telegram", (s, d))
with app.db() as c:
    row = dict(c.execute("SELECT * FROM users WHERE username_lc = 'tg_user1'").fetchone())
check("…verified_hash = HMAC(chat id); the chat id itself is not stored",
      row["verified_hash"] == app.contact_hash("telegram", "424242") and "424242" not in json.dumps(row), row)
s, d, _ = call("POST", "/api/register", {"username": "tg_user2", "password": PW, "consent": True, "channel": "telegram"})
reply = bot_start(424242, "/start " + d["url"].split("start=")[1])
s2, d2, tok = call("POST", "/api/register/status", {"reg_token": d["reg_token"]})
check("the same Telegram chat for a second account -> bot says «already linked», status 409, no account",
      "уже привязан к другому аккаунту" in reply and s2 == 409 and d2["detail"] == ru("contact_taken_telegram") and tok is None
      and users_count() == n0 + 2, (reply[:80], s2, d2))
check("a used / unknown bot link -> «link expired, start again»", "устарела" in bot_start(5555, "/start reg_" + "A" * 32))

# ---------------------------------------------------------------- 3. NO conflict with the SOS mailing registry
MAILS.clear()
s, d, _ = call("POST", "/api/admin/sos/volunteers", {"region": "ala", "channel": "email", "destination": "Help@Lapa-Shelter.kz",
                                                     "label": "Приют «Лапа»"}, t_admin)
check("admin adds a shelter e-mail -> 201, invitation sent, waiting for «I'm in»",
      s == 201 and d["invited"] is True and d["pending"] is True and len(MAILS) == 1, (s, d))
inv = MAILS[-1]
check("invitation: from admin@khalen-k.com, to the shelter", inv["from"] == "Khalen K <admin@khalen-k.com>"
      and inv["to"] == ["help@lapa-shelter.kz"], inv.get("from"))
check("invitation is PLAIN TEXT only: no HTML part, no tags, no banners / buttons / emoji",
      "html" not in inv and not re.search(r"<[a-zA-Z/][^>]*>", inv["text"]) and "🐾" not in inv["text"] and "🐾" not in inv["subject"], inv.keys())
check("invitation: calm subject in the administrator's language, no caps / mailing markers",
      inv["subject"] == "Приглашение в волонтёрскую сеть Khalen K", inv["subject"])
check("invitation: the warm personal text from the founder, no bureaucratese",
      all(x in inv["text"] for x in ("Здравствуйте, Приют «Лапа»!", "Я основатель волонтёрской инициативы Khalen K",
                                     "Никакого спама и коммерции", "С уважением,\nоснователь Khalen K")), inv["text"][:400])
confirm_url = re.search(r"^Подтвердить участие: (https://khalen-k\.com/api/sos/verify\?token=[\w\-]+)$", inv["text"], re.M).group(1)
unsub_url = re.search(r"^Отписаться: (https://khalen-k\.com/api/sos/unsubscribe\?token=[\w\-]+)$", inv["text"], re.M).group(1)
check("invitation: plain links on their own lines (confirm + one-click unsubscribe) + List-Unsubscribe headers",
      confirm_url and unsub_url and inv["headers"]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
      and inv["headers"]["List-Unsubscribe"] == f"<{unsub_url}>", inv.get("headers"))
kk_s, kk_t = mailer.invite_email(("Алматы", "Алматы", "Almaty"), "", "https://c", "https://u", "kk")
en_s, en_t = mailer.invite_email(("Алматы", "Алматы", "Almaty"), "", "https://c", "https://u", "en")
check("invitation in Kazakh / English when the admin works in that language",
      kk_s == "Khalen K еріктілер желісіне шақыру" and "негізін қалаушымын" in kk_t and "Қатысуды растау: https://c" in kk_t
      and "Бас тарту: https://u" in kk_t and en_s == "An invitation to the Khalen K volunteer network"
      and "I’m the founder" in en_t and "Confirm participation: https://c" in en_t and "Unsubscribe: https://u" in en_t, (kk_s, en_s))
fake = mailer.invite_email(("a", "b", "c"), "Лапа\nSubject: x\nhttps://evil", "https://c", "https://u")[1]
check("the label cannot add lines of its own to the letter", "\nSubject: x" not in fake and "\nhttps://evil" not in fake, fake[:80])
s, d, _ = call("POST", "/api/admin/sos/volunteers", {"region": "ala", "channel": "email", "destination": "kk@lapa-shelter.kz"},
               t_admin, headers=[("x-lang", "kk")])
check("admin panel in Kazakh -> the invitation goes out in Kazakh", s == 201 and MAILS[-1]["subject"] == kk_s, (s, MAILS[-1]["subject"]))
with app.db() as c:
    c.execute("DELETE FROM sos_volunteers WHERE destination = 'kk@lapa-shelter.kz'")
MAILS[:] = [inv]
with app.db() as c:
    vol = dict(c.execute("SELECT * FROM sos_volunteers WHERE destination = 'help@lapa-shelter.kz'").fetchone())
check("registry entry: source admin, is_verified 0 until «I'm in»", vol["source"] == "admin" and vol["is_verified"] == 0, vol)

# an alert in the region: the invited (unconfirmed) shelter gets NOTHING yet
s, d, _ = call("POST", "/api/sos", {"region": "ala", "category": "injured", "landmark": "Остановка у рынка",
                                    "description": "Собака хромает, нужна помощь", "contact_info": "+7 701 555 44 33",
                                    "consent": True}, t_admin)
alert1 = d["id"]
check("no alerts to an invited shelter before it confirms", not any(m["to"] == ["help@lapa-shelter.kz"] for m in MAILS[1:]),
      [m["to"] for m in MAILS])

# the shelter's person registers an account on the SAME address
MAILS.clear()
s, d, _ = call("POST", "/api/register", {"username": "lapa_shelter", "password": PW, "consent": True, "channel": "email",
                                         "email": "HELP@lapa-shelter.kz"})
check("NO conflict: the address in sos_volunteers does not block the sign-up (202 + code)", s == 202 and len(MAILS) == 1, (s, d))
s, d, tok_lapa = call("POST", "/api/register/confirm", {"reg_token": d["reg_token"], "code": last_code()})
check("…account created (201)", s == 201 and tok_lapa, (s, d))
me = call("GET", "/api/me", None, tok_lapa)[1]
check("…and it can close SOS alerts with a photo report right away (hash matches the admin's entry)",
      me["can_close_reports"] is True, me)
s, d, _ = call("POST", f"/api/sos/{alert1}/report", {"text": "Отвезли в клинику, всё хорошо", "photos": [jpeg()]}, tok_lapa)
check("…it really closes an alert", s == 200 and d["status"] == "resolved", (s, d))

# «I'm in» from the invitation -> alerts start
s, *_ = call("GET", confirm_url.replace("https://khalen-k.com", ""))
with app.db() as c:
    check("«I'm in» confirms the invitation (is_verified = 1)", s == 303 and c.execute(
        "SELECT is_verified FROM sos_volunteers WHERE destination = 'help@lapa-shelter.kz'").fetchone()[0] == 1)
MAILS.clear()
call("POST", "/api/sos", {"region": "ala", "category": "lost", "landmark": "Парк у озера", "description": "Потерялась кошка, рыжая",
                          "contact_info": "+7 701 555 44 33", "consent": True}, t_admin)
alert_mail = next((m for m in MAILS if m["to"] == ["help@lapa-shelter.kz"]), None)
check("after «I'm in» the shelter receives SOS alerts — from admin@khalen-k.com",
      alert_mail is not None and alert_mail["from"] == "Khalen K <admin@khalen-k.com>", [m["to"] for m in MAILS])

# an administrator's invitation lives 7 days (168 h); a self-subscription 48 h
check("TTL constants: invitation 7 days = 168 h, self-subscription 48 h",
      app.INVITE_TTL == app.dt.timedelta(hours=168) and app.VERIFY_TTL == app.dt.timedelta(hours=48))
check("invitation text names the 7-day link (ru / kk / en)",
      "Ссылка действует 7 дней." in inv["text"]
      and "Сілтеме 7 күн жарамды." in mailer.invite_email(("a", "b", "c"), "", "https://c", "https://u", "kk")[1]
      and "The link is valid for 7 days." in mailer.invite_email(("a", "b", "c"), "", "https://c", "https://u", "en")[1])


def invite(dest, age_hours):
    MAILS.clear()
    call("POST", "/api/admin/sos/volunteers", {"region": "ast", "destination": dest}, t_admin)
    tok = re.search(r"verify\?token=([\w\-]+)", MAILS[-1]["text"]).group(1)
    with app.db() as c:
        c.execute("UPDATE sos_volunteers SET created_at = ? WHERE destination = ?",
                  (app._iso(app._utcnow() - app.dt.timedelta(hours=age_hours)), dest))
    return tok


def exists(dest):
    with app.db() as c:
        return c.execute("SELECT COUNT(*) FROM sos_volunteers WHERE destination = ?", (dest,)).fetchone()[0] == 1


def verified(dest):
    with app.db() as c:
        r = c.execute("SELECT is_verified FROM sos_volunteers WHERE destination = ?", (dest,)).fetchone()
    return bool(r and r[0])


tok_day3 = invite("day3@shelter.kz", 72)            # past the 48-hour self-subscription limit
tok_day6 = invite("day6@shelter.kz", 167)           # 1 hour before the 7-day limit
tok_day8 = invite("day8@shelter.kz", 169)           # 1 hour after it
# a self-subscription 49 h old in the same run: the 48-hour rule must still apply to it
with app.db() as c:
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, verify_token, unsubscribe_token, created_at) "
              "VALUES ('ast', 'email', 'self49@mail.kz', 'self', 0, 'SELFTOKEN49', 'U49', ?)",
              (app._iso(app._utcnow() - app.dt.timedelta(hours=49)),))
for t in (tok_day3, tok_day8, "SELFTOKEN49"):
    call("GET", f"/api/sos/verify?token={t}")
check("invitation link on day 3 (after 48 h) still works -> «I'm in» confirmed", verified("day3@shelter.kz"))
check("invitation link after 7 days (169 h) no longer works", not verified("day8@shelter.kz"))
check("self-subscription link after 49 h no longer works (48 h rule unchanged)", not verified("self49@mail.kz"))
app.sos_cleanup()
check("cleanup keeps an invitation that is 167 h old (inside 7 days)", exists("day6@shelter.kz"))
check("cleanup deletes an unconfirmed invitation older than 7 days", not exists("day8@shelter.kz"))
check("cleanup deletes an unconfirmed self-subscription older than 48 h", not exists("self49@mail.kz"))
check("a confirmed invitation is never swept, whatever its age", exists("day3@shelter.kz"))
s, *_ = call("GET", f"/api/sos/verify?token={tok_day6}")
check("…and the 167-hour invitation can still be confirmed", verified("day6@shelter.kz"))
# an expired (not yet swept) invitation does not block inviting the same address again
invite("again@shelter.kz", 200)
MAILS.clear()
s, d, _ = call("POST", "/api/admin/sos/volunteers", {"region": "ast", "destination": "again@shelter.kz"}, t_admin)
check("re-inviting an address whose 7-day link expired -> 201 + a new invitation", s == 201 and d["invited"] and len(MAILS) == 1, (s, d))

# one-click unsubscribe removes the entry — and the right to close
s, *_ = call("POST", unsub_url.replace("https://khalen-k.com", ""))
me = call("GET", "/api/me", None, tok_lapa)[1]
check("one-click unsubscribe deletes the entry and revokes the right to close", s == 200 and me["can_close_reports"] is False, (s, me))

# a Telegram shelter added by the admin, then the same chat signs up via the bot
s, d, _ = call("POST", "/api/admin/sos/volunteers", {"region": "ala", "channel": "telegram", "destination": "777000111"}, t_admin)
s1, d1, _ = call("POST", "/api/register", {"username": "tg_shelter", "password": PW, "consent": True, "channel": "telegram"})
bot_start(777000111, "/start " + d1["url"].split("start=")[1])
s2, d2, tok_ts = call("POST", "/api/register/status", {"reg_token": d1["reg_token"]})
check("Telegram: a chat in the registry (added by the admin) signs up without conflict and can close alerts",
      s == 201 and s2 == 201 and call("GET", "/api/me", None, tok_ts)[1]["can_close_reports"] is True, (s, s2, d2))

# ---------------------------------------------------------------- 4. sender, bot name, Google, docs
check("mailer default sender: «Khalen K <admin@khalen-k.com>»", mailer.RESEND_FROM == "Khalen K <admin@khalen-k.com>"
      and mailer.DEFAULT_FROM == "Khalen K <admin@khalen-k.com>", mailer.RESEND_FROM)
src = {n: open(os.path.join(_paths.BACKEND, *n.split("/")), encoding="utf-8").read()
       for n in ("mailer.py", "telegram_bot.py", "app.py", "../web/index.html", "../web/app.js", "../web/i18n.js")}
check("no old sender sos@khalen-k.com left anywhere", not any("sos@khalen-k.com" in t for t in src.values()))
check("no doubled bot name («khalen_k sos halen_k sos» / «halen_k») anywhere",
      not any(re.search(r"halen_k\s*sos\s*halen|\bhalen_k\b", t, re.I) for t in src.values()))
i18n = src["../web/i18n.js"]
step1 = re.search(r"'sos\.tgStep1': \{(.*?)\},\n", i18n).group(1)
check("SOS Telegram tab names the bot once (in the button), not twice", "{bot}" not in step1 and "{bot}" in
      re.search(r"'sos\.tgOpen': \{(.*?)\},\n", i18n).group(1))
check("registration form: e-mail / Telegram choice + mandatory consent in index.html",
      all(x in src["../web/index.html"] for x in ('name="reg-ch" value="email"', 'name="reg-ch" value="telegram"', 'id="reg-consent"',
                                                  'id="reg-code"', 'id="reg-tg-link"'))
      and "postJson('register/confirm'" in src["../web/app.js"] and "postJson('register/status'" in src["../web/app.js"])
check("Google sign-in is still offered", "/api/auth/google" in src["../web/index.html"] and call("GET", "/api/auth/providers")[0] == 200)
html = src["../web/index.html"]
check("Policy + Terms (current consent version) (3 languages): mandatory one-time e-mail / Telegram confirmation, HMAC hash only",
      html.count(app.CONSENT_VERSION) >= 6 and "при регистрации по логину и паролю</b> требуется однократное подтверждение" in html
      and "логин мен құпиясөз арқылы тіркелу кезінде</b>" in html and "signing up with a username and password</b> requires" in html
      and "Приюту или волонтёру, которого добавил администратор, приходит одно письмо-приглашение" in html)
check("Policy (current consent version) §9 (3 languages): EXIF/GPS-free SOS photos are attached to the alert e-mail",
      "К срочному письму-уведомлению подтверждённым волонтёрам и приютам прикладываются очищенные от EXIF/GPS-метаданных "
      "фото животного из SOS-сигнала и ссылка на карточку на сайте" in html
      and "EXIF/GPS-метадеректерінен тазартылған фотолары және сайттағы карточкаға сілтеме тіркеледі" in html
      and "cleaned of EXIF/GPS metadata, as attachments, together with a link to the alert on the website" in html
      and "фото не вкладываются" not in html and "not attached to e-mails" not in html and "фото тіркелмейді" not in html
      and "v2.3-2026" not in html)
check("Policy §9 (3 languages): the administrator's invitation link is valid 7 days (168 h), self-subscription 48 h",
      "Ссылка-приглашение действует 7 дней (168 часов)" in html and "Шақыру сілтемесі 7 күн (168 сағат) жарамды" in html
      and "The invitation link is valid for 7 days (168 hours)" in html
      and html.count("48 часов") >= 1 and "48 сағат" in html and "48 hours" in html
      and "приглашение хранится, пока его не подтвердят" not in html)
NR = {"ru": "Это автоматическое письмо — отвечать на него не нужно, ответы на этот адрес не доставляются. "
            "Для связи с инициативой Khalen K: halen06@mail.ru",
      "kk": "Бұл автоматты түрде жіберілген хат — оған жауап берудің қажеті жоқ, бұл мекенжайға жауаптар қабылданбайды. "
            "Khalen K бастамасымен байланыс: halen06@mail.ru",
      "en": "This is an automated message — please do not reply, as replies to this address are not received. "
            "Contact Khalen K initiative: halen06@mail.ru"}
check("no-reply note: exact wording in mailer (ru / kk / en)", mailer.NOREPLY == NR, mailer.NOREPLY)
inv_t = {lg: mailer.invite_email(("a", "b", "c"), "", "https://c", "https://u", lg)[1] for lg in ("ru", "kk", "en")}
check("invitation: the no-reply note at the very end, in the letter's language only",
      all(inv_t[lg].rstrip().endswith(NR[lg]) and all(NR[o] not in inv_t[lg] for o in NR if o != lg) for lg in NR)
      and inv["text"].rstrip().endswith(NR["ru"]), inv["text"][-200:])
sos_s, sos_t, sos_h = mailer.sos_email({"id": 1, "category": "lost"}, ("a", "b", "c"), "https://u", attached=1)
for name, body in {"code": mailer.code_email("123456")[1], "subscription confirmation": mailer.verify_email(("a", "b", "c"), "https://v", "https://u")[1],
                   "test e-mail": mailer.test_email()[1], "SOS text/plain": sos_t}.items():
    check(f"{name}: no-reply note in ҚАЗ / РУС / ENG at the end", all(NR[lg] in body for lg in NR)
          and body.rstrip().splitlines()[-1] in NR.values(), body[-250:])
check("SOS HTML: the no-reply note in 3 languages (escaped, plain grey text)",
      all(mailer.html.escape(NR[lg]) in sos_h for lg in NR), sos_h[-400:])
# ---------------------------------------------------------------- unsubscribe log for the administrator (Zero-PII)
def db_dump():
    with app.db() as c:
        return "\n".join(str(tuple(r)) for t in ("sos_volunteers", "sos_unsubscribed") for r in c.execute(f"SELECT * FROM {t}")).lower()


def unsub_log():
    return call("GET", "/api/admin/sos/volunteers", None, t_admin)[1]["unsubscribed"]


MAILS.clear()
s, d, _ = call("POST", "/api/admin/sos/volunteers", {"region": "kar", "destination": "Help@Dobrye-Ruki.kz",
                                                     "label": "Приют Добрые руки"}, t_admin)
u_tok = re.search(r"unsubscribe\?token=([\w\-]+)", MAILS[-1]["text"]).group(1)
check("admin adds a shelter with a label (Название приюта / метка)", s == 201 and "help@dobrye-ruki.kz" in db_dump(), (s, d))
call("POST", f"/api/sos/unsubscribe?token={u_tok}")                         # one-click from the mail client
rec = next((x for x in unsub_log() if x["label"] == "Приют Добрые руки"), None)
check("one-click unsubscribe: the e-mail is erased from the DB (registry AND log)",
      "help@dobrye-ruki.kz" not in db_dump() and "dobrye-ruki" not in db_dump(), "")
check("…«Unsubscribed» log: shelter label, region, «added by admin», reason, date — no address at all",
      rec is not None and rec["region"] == "kar" and rec["source"] == "admin" and rec["reason"] == "link" and rec["status"] == "declined"
      and rec["masked"] == "" and rec["channel"] == "email" and rec["unsubscribed_at"][:10] == app._today(), rec)

with app.db() as c:                       # a self-subscribed volunteer (confirmed), no label
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at) "
              "VALUES ('ala', 'email', 'alexander.private@mail.ru', 'self', 1, 'UNSUB-ALEX', ?)", (app._now_iso(),))
s, *_ = call("GET", "/api/sos/unsubscribe?token=UNSUB-ALEX")
rec = next((x for x in unsub_log() if x["masked"].endswith("@mail.ru")), None)
check("self-subscriber unsubscribes via the link -> address erased, log shows only «al***@mail.ru»",
      "alexander" not in db_dump() and rec is not None and rec["masked"] == "al***@mail.ru" and rec["label"] == ""
      and rec["source"] == "self" and rec["region"] == "ala" and rec["status"] == "declined", rec)
check("an unknown / reused unsubscribe token adds nothing to the log",
      (lambda n: (call("GET", "/api/sos/unsubscribe?token=UNSUB-ALEX"), len(unsub_log()) == n)[1])(len(unsub_log())))

app._TgStore.subscribe("700100200", "shy", "ru")
bot_start(700100200, "/stop")
rec = next((x for x in unsub_log() if x["channel"] == "telegram"), None)
check("/stop in the Telegram bot -> chat id erased, log: «Telegram ***200», region, status «declined»",
      "700100200" not in db_dump() and rec is not None and rec["masked"] == "Telegram ***200" and rec["label"] == "" and rec["status"] == "declined"
      and rec["region"] == "shy" and rec["reason"] == "bot_stop" and rec["source"] == "self", rec)
check("ME panel: «Unsubscribed (removed)» block + «Clear record» + label field in index.html / app.js / i18n",
      'id="sos-admin-unsub"' in html and "admin/sos/unsubscribed/" in src["../web/app.js"]
      and "'sosAdmin.unsubTitle': { kk: 'Жазылымнан бас тартқандар (жойылғандар)', ru: 'Отписавшиеся (удалённые)'" in src["../web/i18n.js"]
      and "Название приюта / метка (необязательно)" in src["../web/i18n.js"] and 'id="sos-admin-label"' in html)
# the volunteer BLOCKS @khalen_sos_bot: the next broadcast drops the subscription and logs «bot blocked»;
# after unblocking, /start subscribes them again without any conflict
CHAT = "700300400"


def tg_sub():
    with app.db() as c:
        return c.execute("SELECT * FROM sos_volunteers WHERE channel = 'telegram' AND destination = ?", (CHAT,)).fetchone()


def deliver_to(row):
    sent = {"email": 0, "telegram": 0, "limited": 0, "tg_removed": 0, "tg_failed": 0}
    app.asyncio.run(app._deliver(row, {"id": 1, "category": "lost", "region": "ast", "landmark": "Вокзал",
                                       "description": "Щенок", "photos_json": "[]"}, ("Астана", "Астана", "Astana"), sent))
    return sent


bot_start(int(CHAT), "/start ru_ast")
first = tg_sub()
TG_BLOCKED.add(CHAT)
sent = deliver_to(first)
blocked = [x for x in unsub_log() if x["reason"] == "bot_blocked"]
check("user blocked the bot -> subscription removed, journal «bot blocked» (region, «self», no chat id)",
      first is not None and sent["tg_removed"] == 1 and tg_sub() is None and len(blocked) == 1
      and blocked[0]["region"] == "ast" and blocked[0]["source"] == "self" and blocked[0]["masked"] == "Telegram ***400" and blocked[0]["status"] == "bot_blocked"
      and CHAT not in db_dump(), (sent, blocked))
TG_BLOCKED.discard(CHAT)                  # the user unblocks @khalen_sos_bot and presses /start again
reply = bot_start(int(CHAT), "/start")
check("after unblocking: /start answers with the language choice (no error)", bool(reply), reply)
bot_start(int(CHAT), "/start ru_ast")
again = tg_sub()
check("…and re-subscribing works: a fresh active subscription, no conflict with the «bot blocked» record",
      again is not None and again["is_verified"] == 1 and again["region"] == "ast" and again["unsubscribe_token"] != first["unsubscribe_token"]
      and any(x["reason"] == "bot_blocked" for x in unsub_log()), dict(again) if again else None)
sent = deliver_to(again)
check("…alerts reach the chat again", sent["telegram"] == 1 and sent["tg_removed"] == 0, sent)
bid = blocked[0]["id"]
s, *_ = call("DELETE", f"/api/admin/sos/unsubscribed/{bid}", None, t_admin)
check("admin clears the «bot blocked» record; the new subscription stays", s == 200 and tg_sub() is not None
      and all(x["id"] != bid for x in unsub_log()), s)
bot_start(int(CHAT), "/stop")             # tidy up (logged as /stop)

rid = rec["id"]
s, *_ = call("DELETE", f"/api/admin/sos/unsubscribed/{rid}", None, tok_anna)
check("a normal user cannot clear the log (403)", s == 403, s)
s, *_ = call("DELETE", f"/api/admin/sos/unsubscribed/{rid}", None, t_admin)
check("admin «Clear record» -> 200 and the record is gone", s == 200 and all(x["id"] != rid for x in unsub_log()), s)
s, *_ = call("DELETE", f"/api/admin/sos/unsubscribed/{rid}", None, t_admin)
check("clearing it again -> 404", s == 404, s)
check("Policy §9 (3 languages): unsubscribe log keeps only a masked mark (first 2 characters) or the shelter name + date",
      "<b>Журнал отписок.</b>" in html and "первые 2 символа адреса с доменом (например, al***@mail.ru" in html
      and "<b>Бас тарту журналы.</b>" in html and "алғашқы 2 таңбасы доменімен" in html
      and "<b>Unsubscribe log.</b>" in html and "the first 2 characters of the address with its domain" in html
      and "Telegram ***148" in html and "«отказался»" in html and "«бот заблокирован»" in html and "«срок истёк»" in html
      and "«бас тартты»" in html and "«бот бұғатталған»" in html and "«мерзімі өтті»" in html
      and "“declined”" in html and "“bot blocked”" in html and "“expired”" in html and "TG-подписчик" not in html)

# status column: «declined» after the unsubscribe link (the main case), «expired» for an unanswered 7-day invitation
MAILS.clear()
call("POST", "/api/admin/sos/volunteers", {"region": "ala", "destination": "Anna.Shelter@gmail.com"}, t_admin)
link = re.search(r"https://khalen-k\.com(/api/sos/unsubscribe\?token=[\w\-]+)", MAILS[-1]["text"]).group(1)
s, _, hdrs = call("GET", link)
rec = next((x for x in unsub_log() if x["masked"] == "an***@gmail.com"), None)
check("unsubscribe link -> status «declined» (отказался): masked e-mail, region, date; address gone from the DB",
      s == 303 and rec is not None and rec["status"] == "declined" and rec["region"] == "ala" and rec["source"] == "admin"
      and rec["unsubscribed_at"][:10] == app._today() and "anna.shelter" not in db_dump(), (s, rec))
exp = {x["masked"]: x for x in unsub_log() if x["status"] == "expired"}
check("7-day invitation unanswered -> status «expired» (by cleanup and on re-inviting); self-subscriptions are not logged",
      exp.get("da***@shelter.kz", {}).get("source") == "admin" and "ag***@shelter.kz" in exp
      and not any(x["masked"].startswith("se***") for x in unsub_log()), sorted(exp))
i18n_src = src["../web/i18n.js"]
check("ME panel: «Status» column — отказался / бас тартты / declined, бот заблокирован, срок истёк (3 languages)",
      "'sosAdmin.status.declined': { kk: 'бас тартты', ru: 'отказался', en: 'declined' }" in i18n_src
      and "'sosAdmin.status.bot_blocked': { kk: 'бот бұғатталған', ru: 'бот заблокирован', en: 'bot blocked' }" in i18n_src
      and "'sosAdmin.status.expired': { kk: 'мерзімі өтті', ru: 'срок истёк', en: 'expired' }" in i18n_src
      and "t('sosAdmin.col.status')" in src["../web/app.js"] and "'sosAdmin.status.' + (x.status" in src["../web/app.js"])

here = _paths.BACKEND
visible = {n: open(os.path.join(here, *n.split("/")), encoding="utf-8").read()
           for n in ("../web/index.html", "../web/i18n.js", "../web/app.js", "../web/manifest.json", "messages.py",
                     "gemini.py", "mailer.py", "telegram_bot.py")}
old_names = re.compile(r"(ИИ|ЖИ)-\s*(Юрист|юрист|Заңгер|заңгер)|AI[\s-]+lawyer", re.I)
check("old names «ИИ-Юрист» / «ИИ-Заңгер» / «AI lawyer» are gone from the interface, documents, messages and prompts",
      not any(old_names.search(t) for t in visible.values()), [n for n, t in visible.items() if old_names.search(t)])
i18n = visible["../web/i18n.js"]
check("new name «K-Ai APPK» + the tool name in the menu and the section title (ҚАЗ / РУС / ENG)",
      "'nav.lawyer': { kk: 'K-Ai APPK (Жауаптарды ЖИ-талдағыш)', ru: 'K-Ai APPK (ИИ-анализатор отписок)', en: 'K-Ai APPK (AI Response Analyzer)' }" in i18n
      and "'law.title': { kk: 'K-Ai APPK — Жауаптарды ЖИ-талдағыш', ru: 'K-Ai APPK — ИИ-анализатор отписок', en: 'K-Ai APPK — AI Response Analyzer' }" in i18n
      and "'law.titleCode': { kk: '(ӘРПК)', ru: '(АППК РК)', en: '(APPC RK)' }" in i18n
      and 'data-i18n="nav.lawyerShort"' in html and "«ИИ-анализатор отписок Khalen K»" in visible["messages.py"]
      and "«Khalen K Жауаптарды ЖИ-талдағышы»" in visible["messages.py"] and "Khalen K AI Response Analyzer" in visible["messages.py"])
check("Terms / Policy (current consent version) use the new name in all 3 languages; §2 still says the service is not a lawyer",
      html.count(app.CONSENT_VERSION) >= 6 and "v2.4-2026" not in html
      and "4. Правила публикаций и использования ИИ-анализатора отписок" in html
      and "4. Жарияланымдар және Жауаптарды ЖИ-талдағышты пайдалану қағидалары" in html
      and "4. Rules for posting and for using the AI Response Analyzer" in html
      and "обратитесь к юристу" in html and "заңгерге жүгініңіз" in html and "consult a lawyer" in html
      and "Сервис не является адвокатом" in html)
check("manifest: app name with the new tool name", "ИИ-анализатор отписок" in visible["../web/manifest.json"])
css = open(os.path.join(_paths.WEB, "app.css"), encoding="utf-8").read()
brand = re.search(r'<a class="brand"[^>]*>(.*?)</a>', html, re.S).group(1).strip()
check("header: text-only «Khalen K», no square «KK» logo tile",
      brand == '<span class="brand-name">Khalen K</span>' and "brand-logo" not in html + css
      and not re.search(r"\.brand-name\s*\{\s*display:\s*none", css), brand)
check("mailer: no marketing templates left (no _layout / _button / tables / gradients)",
      not any(x in src["mailer.py"] for x in ("def _layout", "def _button", "<table", "gradient", "box-shadow")))
check("codes / subscription confirmations / invitations / test e-mail: text/plain only, never an HTML part",
      all(len(t) == 2 and not re.search(r"<[a-zA-Z/][^>]*>", t[1]) for t in (
          mailer.code_email("123456"), mailer.verify_email(("a", "b", "c"), "https://v", "https://u"),
          mailer.invite_email(("a", "b", "c"), "x", "https://c", "https://u"), mailer.test_email())))

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all sign-up / invitation checks passed'}")
raise SystemExit(1 if fails else 0)
