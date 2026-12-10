"""Telegram bot «SOS: Paws»: webhook secret, /start (languages, regions, deep link), region choice,
/stop, broadcast of a new alert, a blocked bot (403) during the broadcast, Zero-Log.
Real ASGI app on a throw-away DB, Telegram API mocked: python test_telegram.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import contextlib
import io
import json
import os
import tempfile

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"), "GEOIP_PATH": "/nonexistent.mmdb",
                   "TELEGRAM_BOT_TOKEN": "123456:TEST-TOKEN", "TELEGRAM_BOT_USERNAME": "khalen_sos_test_bot",
                   "TELEGRAM_WEBHOOK_SECRET": "s3cr3t-webhook-token"})
import httpx  # noqa: E402

import app  # noqa: E402
import mailer  # noqa: E402
import telegram_bot  # noqa: E402
from regions import REGIONS  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []
CALLS = []                      # every Bot API call: (method, payload)
BLOCKED = {"777000111", "777000333"}   # chats that blocked the bot -> 403
GONE = {"777000222"}            # deleted chats -> 400 chat not found


def tg_api(request):
    method = request.url.path.rsplit("/", 1)[-1]
    payload = json.loads(request.content or b"{}")
    CALLS.append((method, payload))
    chat = str(payload.get("chat_id", ""))
    if method == "sendMessage" and chat in BLOCKED:
        return httpx.Response(403, json={"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked by the user"})
    if method == "sendMessage" and chat in GONE:
        return httpx.Response(400, json={"ok": False, "error_code": 400, "description": "Bad Request: chat not found"})
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})


mailer._transport = httpx.MockTransport(tg_api)
mailer.RESEND_API_KEY = ""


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


SECRET = [("x-telegram-bot-api-secret-token", "s3cr3t-webhook-token")]
UID = 900000
LOG = io.StringIO()


def hook(update, secret=SECRET):
    """POST an update to the webhook (stdout captured for the Zero-Log check)."""
    global UID
    UID += 1
    update = {"update_id": UID, **update}
    with contextlib.redirect_stdout(LOG):
        return call("POST", "/api/telegram/webhook", update, headers=secret)


def message(chat_id, text, chat_type="private", lang="ru", first="Айгерим", username="aigerim_secret"):
    return {"message": {"message_id": 5, "text": text, "date": 0,
                        "chat": {"id": int(chat_id), "type": chat_type, "first_name": first, "username": username},
                        "from": {"id": int(chat_id), "is_bot": False, "first_name": first, "username": username,
                                 "language_code": lang}}}


def callback(chat_id, data, cq_id="cq1"):
    return {"callback_query": {"id": cq_id, "data": data, "from": {"id": int(chat_id), "first_name": "Айгерим"},
                               "message": {"message_id": 42, "chat": {"id": int(chat_id), "type": "private"}, "text": "…"}}}


def subs(chat_id):
    with app.db() as c:
        return [dict(r) for r in c.execute("SELECT region, channel, is_verified, source, lang FROM sos_volunteers "
                                           "WHERE destination = ?", (str(chat_id),))]


def last(method):
    return next((p for m, p in reversed(CALLS) if m == method), None)


CHAT = "555000111"

# ---------------------------------------------------------------- webhook security
s, _ = hook(message(CHAT, "/start"), secret=[])
check("webhook without the secret header -> 403", s == 403, s)
s, _ = hook(message(CHAT, "/start"), secret=[("x-telegram-bot-api-secret-token", "wrong")])
check("webhook with a wrong secret -> 403", s == 403, s)
check("…and nothing was sent to Telegram", not CALLS, CALLS)
s, _ = call("POST", "/api/telegram/webhook", None, headers=SECRET)
check("malformed body is acknowledged (no Telegram retry storm)", s == 200, s)
saved = app.TELEGRAM_WEBHOOK_SECRET
app.TELEGRAM_WEBHOOK_SECRET = ""
s, _ = hook(message(CHAT, "/start"), secret=[("x-telegram-bot-api-secret-token", "")])
app.TELEGRAM_WEBHOOK_SECRET = saved
check("webhook is closed (404) while no secret is configured", s == 404, s)

# ---------------------------------------------------------------- /start -> languages -> regions -> subscribed
CALLS.clear()
s, d = hook(message(CHAT, "/start"))
msg = last("sendMessage")
check("/start -> 200 and a reply", s == 200 and msg is not None, (s, CALLS))
check("/start: trilingual greeting", msg and all(x in msg["text"] for x in ("Сәлеметсіз бе", "Здравствуйте", "Hello")), msg)
langs = [b["callback_data"] for row in msg["reply_markup"]["inline_keyboard"] for b in row] if msg else []
check("/start: language buttons ҚАЗ / РУС / ENG", langs == ["l:kk", "l:ru", "l:en"], langs)

CALLS.clear()
hook(callback(CHAT, "l:kk"))
check("callback is always answered (spinner stops)", last("answerCallbackQuery") == {"callback_query_id": "cq1"}, CALLS)
ed = last("editMessageText")
regions = [b for row in ed["reply_markup"]["inline_keyboard"] for b in row] if ed else []
check("language chosen -> region keyboard in Kazakh", ed and "аймақты таңдаңыз" in ed["text"], ed)
check("…with all 20 regions of Kazakhstan (same as GeoIP)", sorted(b["callback_data"].split(":")[2] for b in regions) == sorted(REGIONS)
      and len(regions) == 20, len(regions))
check("…short names, 2 per row", ed and all(len(row) <= 2 for row in ed["reply_markup"]["inline_keyboard"])
      and any(b["text"] == "Шығыс Қазақстан" for b in regions), [b["text"] for b in regions][:6])

CALLS.clear()
hook(callback(CHAT, "r:kk:ala"))
check("region chosen -> subscription stored (telegram, verified, kk)",
      subs(CHAT) == [{"region": "ala", "channel": "telegram", "is_verified": 1, "source": "self", "lang": "kk"}], subs(CHAT))
ed = last("editMessageText")
btns = [b["callback_data"] for row in ed["reply_markup"]["inline_keyboard"] for b in row] if ed else []
check("confirmation names the region + «Change region» / «Unsubscribe» buttons",
      ed and "Алматы" in ed["text"] and btns == ["l:kk", "s:kk"], (ed, btns))

hook(callback(CHAT, "r:kk:ast"))
check("choosing another region replaces the subscription (one per chat)", [x["region"] for x in subs(CHAT)] == ["ast"], subs(CHAT))
hook(callback(CHAT, "r:kk:nowhere"))
hook(callback(CHAT, "r:kk:ala:extra"))
check("unknown region / malformed callback data is ignored", [x["region"] for x in subs(CHAT)] == ["ast"], subs(CHAT))

# ---------------------------------------------------------------- deep link from the website, /help, /region
CHAT2 = "555000222"
CALLS.clear()
hook(message(CHAT2, "/start ru_ala", lang="en"))
check("deep link /start ru_ala: subscribed at once to Almaty in Russian",
      subs(CHAT2) == [{"region": "ala", "channel": "telegram", "is_verified": 1, "source": "self", "lang": "ru"}], subs(CHAT2))
check("…confirmation in Russian", "Подписка оформлена" in (last("sendMessage") or {}).get("text", ""), last("sendMessage"))
CALLS.clear()
hook(message(CHAT2, "/start@khalen_sos_test_bot bogus"))
check("/start@bot with an invalid payload -> the normal greeting", (last("sendMessage") or {}).get("reply_markup", {}).get("inline_keyboard", [[{}]])[0][0].get("callback_data") == "l:kk", last("sendMessage"))
CALLS.clear()
hook(message(CHAT2, "/region"))
check("/region -> region keyboard in the subscriber's language", "Выберите регион" in (last("sendMessage") or {}).get("text", ""), last("sendMessage"))
CALLS.clear()
hook(message(CHAT2, "привет"))
check("any text in a private chat -> help with the current subscription", "Подписка: <b>Алматы</b>" in (last("sendMessage") or {}).get("text", ""), last("sendMessage"))
CALLS.clear()
hook(message("-100777", "hello everyone", chat_type="supergroup"))
check("ordinary messages in groups are ignored (no spam)", not [c for c in CALLS if c[0] == "sendMessage"], CALLS)

# ---------------------------------------------------------------- /stop
CALLS.clear()
hook(message(CHAT2, "/stop"))
check("/stop deletes the chat id from sos_volunteers at once", subs(CHAT2) == [], subs(CHAT2))
check("…and confirms", "Вы отписались" in (last("sendMessage") or {}).get("text", ""), last("sendMessage"))
CALLS.clear()
hook(message(CHAT2, "/stop"))
check("/stop again -> «not subscribed»", "ни на какой регион не подписан" in (last("sendMessage") or {}).get("text", ""), last("sendMessage"))
hook(callback(CHAT, "s:kk"))
check("«Unsubscribe» button removes the subscription too", subs(CHAT) == [], subs(CHAT))

# /stop works even in sleep mode
hook(callback(CHAT, "r:ru:ast"))
app.set_sleep(True)
s, _ = hook(message(CHAT, "/stop"))
app.set_sleep(False)
check("/stop works in sleep mode", s == 200 and subs(CHAT) == [], (s, subs(CHAT)))

# ---------------------------------------------------------------- broadcast of a new alert
OK1, OK2 = "600000001", "600000002"
for chat, lang in ((OK1, "ru"), ("777000111", "kk"), ("777000222", "ru"), (OK2, "en")):
    hook(callback(chat, f"r:{lang}:kar"))
hook(callback("600000099", "r:ru:ala"))                   # another region: must not receive it
with app.db() as c:                                       # a shelter chat added by the admin, which also blocked the bot
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at) "
              "VALUES ('kar', 'telegram', '777000333', 'admin', 1, 'u-adm', ?)", (app._now_iso(),))
    admin_id = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                         "created_at, is_admin) VALUES ('khalen','khalen','!',0,?,?,1)", (app._today(), app._now_iso())).lastrowid
tok = app._issue_token(app.Response(), admin_id)
CALLS.clear()
out = io.StringIO()
with contextlib.redirect_stdout(out):
    s, d = call("POST", "/api/sos", {"region": "kar", "category": "injured", "landmark": "ТЦ «Сити Молл», парковка",
                                     "description": "Собака <b>хромает</b> & дрожит", "contact_info": "+7 701 123 45 67",
                                     "consent": True}, tok)
check("alert created", s == 201, (s, d))
sent = [p for m, p in CALLS if m == "sendMessage"]
to = sorted(str(p["chat_id"]) for p in sent)
check("broadcast goes to every Telegram subscriber of the region only (blocked ones are tried too)",
      to == sorted([OK1, OK2, "777000111", "777000222", "777000333"]), to)
m1 = next((p for p in sent if str(p["chat_id"]) == OK1), {})
check("message: category, landmark, description, contact, «kept until help» note (Russian)",
      all(x in m1.get("text", "") for x in ("Ранен / нужна помощь", "Карагандинская область", "Сити Молл",
                                            "+7 701 123 45 67", "хранится до оказания помощи")), m1.get("text"))
check("user text is HTML-escaped (parse_mode=HTML)", "&lt;b&gt;хромает&lt;/b&gt; &amp;" in m1.get("text", "") and m1.get("parse_mode") == "HTML", m1.get("text"))
btn = m1.get("reply_markup", {}).get("inline_keyboard", [[{}]])[0][0]
check("button-link straight to the card on the website", btn.get("url") == f"https://khalen-k.com/#sos/signal/{d['id']}", btn)
m2 = next((p for p in sent if str(p["chat_id"]) == OK2), {})
check("each subscriber gets it in their own language (English)", "Injured / needs help" in m2.get("text", "") and "Karaganda Region" in m2.get("text", ""), m2.get("text"))
check("no «photos» line for an alert without photos", "📷" not in m1.get("text", ""), m1.get("text"))
check("blocked bot (403) -> the volunteer's subscription is deleted", subs("777000111") == [], subs("777000111"))
check("deleted chat (400 chat not found) -> subscription deleted", subs("777000222") == [], subs("777000222"))
check("…a shelter added by the admin is kept (the admin decides)", [x["source"] for x in subs("777000333")] == ["admin"], subs("777000333"))
check("…and the loop went on: the subscribers after the blocked one still got it", OK2 in to, to)
check("broadcast log: counts only", "telegram=2" in out.getvalue() and "tg_removed=2" in out.getvalue() and "tg_failed=1" in out.getvalue(),
      out.getvalue())

# alert with a photo -> «photos attached» line
import base64  # noqa: E402
from PIL import Image  # noqa: E402
buf = io.BytesIO(); Image.new("RGB", (64, 48), (1, 2, 3)).save(buf, "JPEG")
CALLS.clear()
with contextlib.redirect_stdout(out):
    call("POST", "/api/sos", {"region": "kar", "category": "lost", "landmark": "Парк", "description": "Рыжий кот с ошейником",
                              "contact_info": "@owner_cat", "consent": True,
                              "photos": ["data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()]}, tok)
m1 = next((p for m, p in CALLS if m == "sendMessage" and str(p["chat_id"]) == OK1), {})
check("alert with photos: «📷 photos attached» line", "📷 К сигналу прикреплены фото" in m1.get("text", ""), m1.get("text"))

# an exception for one recipient never stops the broadcast
orig = telegram_bot.send


async def flaky(token, chat_id, text, markup=None):
    if str(chat_id) == OK1:
        raise RuntimeError("boom")
    return await orig(token, chat_id, text, markup)


telegram_bot.send = flaky
CALLS.clear()
with contextlib.redirect_stdout(out):
    call("POST", "/api/sos", {**{"region": "kar", "category": "found", "landmark": "Остановка", "description": "Щенок у остановки",
                                 "contact_info": "@finder_x", "consent": True}}, tok)
telegram_bot.send = orig
check("an error for one recipient does not stop the others", any(str(p.get("chat_id")) == OK2 for m, p in CALLS if m == "sendMessage"), CALLS)

# «Unsubscribe» under an alert answers BELOW it (the alert stays readable)
CALLS.clear()
hook(callback(OK2, "u:en"))
check("«Unsubscribe» under an alert: removed, reply sent as a new message, alert not edited",
      subs(OK2) == [] and last("sendMessage") and not last("editMessageText"), CALLS)

# ---------------------------------------------------------------- site config, card endpoint, Zero-Log
s, cfg = call("GET", "/api/sos/config")
check("/api/sos/config exposes the bot username for the website button", cfg["telegram"] and cfg["telegram_bot"] == "khalen_sos_test_bot", cfg)
s, one = call("GET", f"/api/sos/alert/{d['id']}")
check("/api/sos/alert/<id> returns the card for the link (guest: no contact)", s == 200 and one["id"] == d["id"] and one["contact_info"] is None, one)
s, _ = call("GET", "/api/sos/alert/999999")
check("unknown alert -> 404", s == 404, s)
s, adm = call("GET", "/api/admin/sos/volunteers", cookie=tok)
tg_items = [x for x in adm["items"] if x["channel"] == "telegram" and x["source"] == "self"]
check("ME admin list masks Telegram chat ids of volunteers", tg_items and all(x["destination"].startswith("Telegram ···") for x in tg_items), tg_items)
logs = LOG.getvalue() + out.getvalue()
check("Zero-Log: no chat ids, names, usernames or texts in stdout",
      not any(x in logs for x in (CHAT, CHAT2, OK1, OK2, "777000111", "777000333", "Айгерим", "aigerim_secret", "hello everyone", "123456:TEST")), logs[-800:])
check("Zero-Log: only method + status are printed", "telegram: sendMessage 200" in logs, logs[-400:])

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all Telegram checks passed'}")
raise SystemExit(1 if fails else 0)
