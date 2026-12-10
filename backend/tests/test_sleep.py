"""Nickname uniqueness / «khalen» protection / sleep mode — tested through the real ASGI app
(all middleware included) against a throw-away database: python test_sleep.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import json
import os
import tempfile

os.environ.update({"KHALEN_DB": os.path.join(tempfile.mkdtemp(), "t.db"), "JWT_SECRET": "x" * 48,
                   "TELEGRAM_BOT_TOKEN": "123456:TEST", "TELEGRAM_BOT_USERNAME": "khalen_sos_test_bot",
                   "TELEGRAM_WEBHOOK_SECRET": "hook-secret"})
import app  # noqa: E402
import bcrypt  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, extra if not ok else "")
    if not ok:
        fails.append(name)


async def _call(method, path, body=None, cookie=None, lang="ru"):
    raw = json.dumps(body).encode() if body is not None else b""
    headers = [(b"host", b"test"), (b"x-lang", lang.encode()), (b"content-type", b"application/json")]
    if cookie:
        headers.append((b"cookie", f"khalen_token={cookie}".encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
             "root_path": "", "headers": headers, "client": ("127.0.0.1", 50000), "server": ("test", 80)}
    sent = {"body": b""}
    got_body = False

    async def receive():
        nonlocal got_body
        if got_body:
            await asyncio.sleep(3600)
        got_body = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            sent["status"] = msg["status"]
            sent["headers"] = {k.decode(): v.decode() for k, v in msg["headers"]}
        elif msg["type"] == "http.response.body":
            sent["body"] += msg.get("body", b"")

    await app.app(scope, receive, send)
    data = json.loads(sent["body"]) if sent["body"] else None
    return sent["status"], data, sent.get("headers", {})


def call(*a, **kw):
    return asyncio.run(_call(*a, **kw))


def token_for(uid):
    resp = app.Response()
    return app._issue_token(resp, uid)


# --- accounts: khalen (admin, password set like /root/set-admin-password.sh does) + regular users
with app.db() as c:
    admin_id = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                         "created_at, is_admin) VALUES ('khalen','khalen',?,0,?,?,1)",
                         (bcrypt.hashpw(b"Admin-pass-123", bcrypt.gensalt(4)).decode(), app._today(),
                          app._iso(app._utcnow()))).lastrowid
app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)

REG = {"password": "Str0ng-pass", "consent": True, "channel": "telegram"}   # sign-up needs a contact (v2.3)
PW = bcrypt.hashpw(b"Str0ng-pass", bcrypt.gensalt(4)).decode()
with app.db() as c:                       # accounts as the confirmed sign-up creates them (test_register.py)
    app.create_account(c, "Arman_1", PW)
    app.create_account(c, "bolat_2", PW)
s, d, _ = call("POST", "/api/register", {"username": "ARMAN_1", **REG})
check("register same name in other case -> 409 «Этот никнейм уже занят»", s == 409 and d["detail"] == "Этот никнейм уже занят", (s, d))
with app.db() as c:
    arman = c.execute("SELECT id FROM users WHERE username_lc = 'arman_1'").fetchone()["id"]
    bolat = c.execute("SELECT id FROM users WHERE username_lc = 'bolat_2'").fetchone()["id"]
t_admin, t_arman, t_bolat = token_for(admin_id), token_for(arman), token_for(bolat)

# --- nickname uniqueness through PATCH /api/me/username
s, d, _ = call("PATCH", "/api/me/username", {"username": "Қыран  Дала-1"}, t_arman)
check("Arman sets «Қыран Дала-1»", s == 200 and d["username"] == "Қыран Дала-1", (s, d))
for variant in ["ҚЫРАН ДАЛА-1", "қыран дала-1", "  қыран   ДАЛА-1 "]:
    s, d, _ = call("PATCH", "/api/me/username", {"username": variant}, t_bolat)
    check(f"Bolat takes {variant!r} -> 409", s == 409 and d["detail"] == "Этот никнейм уже занят", (s, d))
s, d, _ = call("POST", "/api/register", {"username": "arman_1", **REG})
check("old login of Arman is free again after rename (sign-up accepted, waiting for the bot)", s == 202, (s, d))
with app.db() as c:
    try:
        c.execute("UPDATE users SET username_lc = ? WHERE id = ?", (app.username_key("Қыран Дала-1"), bolat))
        check("SQLite unique index rejects a duplicate key", False)
    except app.sqlite3.IntegrityError:
        check("SQLite unique index rejects a duplicate key", True)

# --- «khalen» protection
for variant in ["khalen", "KHALEN", "khalen_k", "khalen-k", "Khalen K", "khalen.kz", "Хален", "кhаlеn", "админ", "admin",
                "Admin_2", "әкімші"]:
    s, d, _ = call("PATCH", "/api/me/username", {"username": variant}, t_bolat)
    check(f"PATCH nick {variant!r} -> 400 reserved", s == 400 and d["detail"] == "Этот никнейм зарезервирован", (s, d))
for variant in ["khalen_k", "KHALEN", "khalen.kz", "admin1"]:
    s, d, _ = call("POST", "/api/register", {"username": variant, **REG})
    check(f"register {variant!r} -> 400 reserved", s == 400 and d["detail"] == "Этот никнейм зарезервирован", (s, d))
s, d, _ = call("PATCH", "/api/me/username", {"username": "Новое имя"}, t_admin)
check("khalen changing own nickname -> 403", s == 403 and d["detail"] == "Никнейм администратора нельзя изменить", (s, d))
s, d, _ = call("PATCH", "/api/me/username", {"username": "Новое имя"}, t_admin, lang="kk")
check("… message in Kazakh", s == 403 and d["detail"] == "Әкімшінің никнеймін өзгертуге болмайды", (s, d))

# --- sleep mode
s, d, _ = call("GET", "/api/status")
check("status: awake by default", s == 200 and d.get("sleep") is False and set(d) == {"sleep", "smas_disabled", "sos_disabled", "victories_submit_disabled", "attestation"}, (s, d))
s, d, _ = call("POST", "/api/admin/sleep-mode", {"enabled": True}, t_bolat)
check("normal user cannot switch sleep mode -> 403", s == 403, (s, d))
s, d, _ = call("POST", "/api/admin/sleep-mode", {"enabled": True})
check("guest cannot switch sleep mode -> 401", s == 401, (s, d))
s, d, _ = call("POST", "/api/admin/sleep-mode", {"enabled": True}, t_admin)
check("khalen switches sleep mode ON", s == 200 and d["sleep"] is True, (s, d))

for who, tok in [("guest", None), ("normal user", t_bolat)]:
    for method, path, body in [("GET", "/api/victories", None), ("POST", "/api/analytics/hit", {"event": "page_view"}),
                               ("PATCH", "/api/me/username", {"username": "Ещё ник"}), ("POST", "/api/lawyer/run", None),
                               ("POST", "/api/victories", {"title": "abc", "before": "0123456789", "after": "0123456789", "consent": True}),
                               ("GET", "/api/admin/stats", None)]:
        s, d, h = call(method, path, body, tok)
        check(f"asleep: {who} {method} {path} -> 503", s == 503 and d.get("sleep") is True and h.get("retry-after"), (s, d))
s, d, _ = call("GET", "/api/victories", None, None, lang="en")
check("asleep: 503 message in English", d["detail"] == "The platform is under maintenance — temporarily unavailable", d)
for path in ["/api/status", "/api/health"]:
    s, d, _ = call("GET", path)
    check(f"asleep: {path} stays open", s == 200, (s, d))
s, d, _ = call("GET", "/api/status")
check("asleep: status says sleep=true", d.get("sleep") is True and set(d) == {"sleep", "smas_disabled", "sos_disabled", "victories_submit_disabled", "attestation"}, d)
# «SOS: Paws» works 24/7, so volunteers can register and sign in while the rest of the site sleeps
s, d, _ = call("POST", "/api/login", {"username": "bolat_2", "password": "Str0ng-pass"})
check("asleep: a normal user can still sign in (for SOS)", s == 200, (s, d))
s, d, _ = call("POST", "/api/register", {"username": "night_user9", **REG})
check("asleep: registration stays open (for SOS)", s == 202, (s, d))
s, d, _ = call("GET", "/api/sos/config")
check("asleep: the SOS module answers", s == 200, (s, d))
s, d, _ = call("POST", "/api/login", {"username": "KHALEN", "password": "Admin-pass-123"})
check("asleep: khalen signs in from any device", s == 200, (s, d))
s, d, _ = call("POST", "/api/login", {"username": "khalen", "password": "wrong-pass"})
check("asleep: wrong admin password still 401", s == 401, (s, d))
for method, path in [("GET", "/api/victories"), ("GET", "/api/admin/stats"), ("GET", "/api/admin/users"), ("GET", "/api/me")]:
    s, d, _ = call(method, path, None, t_admin)
    check(f"asleep: khalen {method} {path} -> 200", s == 200, (s, d))
s, d, _ = call("GET", "/api/me", None, t_bolat)
check("asleep: /api/me still answers (page decides what to show)", s == 200 and d["is_admin"] is False, (s, d))

s, d, _ = call("POST", "/api/admin/sleep-mode", {"enabled": False}, t_admin)
check("khalen switches sleep mode OFF", s == 200 and d["sleep"] is False, (s, d))
s, d, _ = call("GET", "/api/victories")
check("awake again: guest sees the feed", s == 200, (s, d))
s, d, _ = call("POST", "/api/login", {"username": "bolat_2", "password": "Str0ng-pass"})
check("awake again: normal sign-in works", s == 200, (s, d))

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all nickname/khalen/sleep-mode checks passed'}")
raise SystemExit(1 if fails else 0)
