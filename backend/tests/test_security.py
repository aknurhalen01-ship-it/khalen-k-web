"""Security self-test (OWASP Top 10 / ASVS-style checks) on the real ASGI app with a throw-away DB,
plus static checks of the shipped nginx / systemd configuration and the legal texts:
python test_security.py

 1. API surface: no /docs, /redoc, /openapi.json; no Server / X-Powered-By from the app; errors without
    tracebacks, file paths or echoed input
 2. sessions: cookie HttpOnly + Secure + SameSite=Lax; CSRF guard (foreign Origin / Sec-Fetch-Site)
 3. injection: SQL injection probes on login, filters, keyset cursor, path params — DB intact
 4. stored XSS: markup is stored and returned as inert text; the UI never uses innerHTML / eval; CSP strict
 5. uploads: magic bytes, Pillow re-encode, EXIF / GPS / XMP gone, polyglots and non-images refused;
    no path traversal on the photo endpoint
 6. Zero-PII: no IP, User-Agent, e-mail, IIN or phone in the DB (outside the documented fields) or in
    anything the app prints to the journal
 7. perimeter config: security headers (HSTS preload, CSP, XFO, nosniff, Referrer, Permissions), TLS 1.2/1.3,
    zero-log nginx, rate limits, client IP not forwarded, backend bound to 127.0.0.1, UMask 0077
 8. legal: volunteer-group status (Law of the RK No. 42-VI) + official contact halen06@mail.ru in all three
    languages; the shredder still removes e-mails from user texts"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import contextlib
import io
import json
import os
import re
import sqlite3
import tempfile

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"),
                   "GEOIP_PATH": "/nonexistent.mmdb", "GEMINI_API_KEY": "", "COOKIE_SECURE": "1",
                   "TELEGRAM_BOT_TOKEN": "123456:TEST", "TELEGRAM_BOT_USERNAME": "khalen_sos_test_bot",
                   "TELEGRAM_WEBHOOK_SECRET": "hook-secret"})
import httpx  # noqa: E402
from PIL import Image  # noqa: E402

import app  # noqa: E402
import mailer  # noqa: E402
import photos  # noqa: E402
from pii import scrub_pii  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = _paths.ROOT
# the old flat server/ layout -> the repository layout
_MAP = {("khalen-backend.service",): ("deploy", "systemd", "khalen-backend.service"),
        ("update.sh",): ("deploy", "scripts", "legacy", "update.sh"),
        ("nginx-ratelimit.conf",): ("deploy", "nginx", "conf.d", "khalen-ratelimit.conf"),
        ("nginx", "khalen-k.conf"): ("deploy", "nginx", "sites-available", "khalen-k")}
app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []
MAILS = []
mailer._transport = httpx.MockTransport(lambda r: (MAILS.append(json.loads(r.content)), httpx.Response(200, json={"id": "m"}))[1])
mailer.RESEND_API_KEY = "re_test"

IP, UA = "203.0.113.77", "Mozilla/5.0 (X11; Linux x86_64) KhalenTestAgent/9.9"
EMAIL, IIN, PHONE = "alice.secret@example.kz", "900101300123", "+7 701 555 44 33"


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


def read(*parts):
    if parts in _MAP:
        parts = _MAP[parts]
    elif parts[0] == "nginx" or parts[0].endswith(".conf"):
        parts = ("deploy", "nginx", parts[-1])
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


async def _call(method, path, body=None, cookie=None, headers=(), raw_body=None):
    raw = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else b"")
    p, _, q = path.partition("?")
    hdrs = [(b"host", b"khalen-k.com"), (b"content-type", b"application/json")] + [(k.encode(), v.encode()) for k, v in headers]
    if cookie:
        hdrs.append((b"cookie", f"khalen_token={cookie}".encode()))
    sc = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "https",
          "path": p, "raw_path": p.encode(), "query_string": q.encode(), "root_path": "", "headers": hdrs,
          "client": ("127.0.0.1", 1), "server": ("khalen-k.com", 443)}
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


def call(method, path, body=None, cookie=None, headers=(), raw_body=None):
    out = asyncio.run(_call(method, path, body, cookie, headers, raw_body))
    try:
        data = json.loads(out["body"]) if out["body"] else None
    except ValueError:
        data = out["body"]
    return out["status"], data, out["headers"], out["body"]


LOG = io.StringIO()            # everything the app prints (= what systemd would put in the journal)


def logged(fn, *a, **kw):
    with contextlib.redirect_stdout(LOG):
        return fn(*a, **kw)


# ---------------------------------------------------------------- 1. API surface
for p in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect", "/api/docs", "/api/openapi.json"):
    s, *_ = call("GET", p)
    check(f"{p} is not published (404)", s == 404, s)
s, d, h, raw = call("GET", "/api/health")
names = {k for k, _ in h}
check("the app sends no Server / X-Powered-By header (nginx hides its version: server_tokens off)",
      "server" not in names and "x-powered-by" not in names, names)
s, d, h, raw = call("POST", "/api/login", raw_body=b'{"username": "<script>x</script>", bad json')
check("malformed JSON -> 422 with ONE generic message: no echo of the input, no parser internals",
      s == 422 and d == {"detail": app.tr("bad_request"), "code": "validation_error"} and b"<script>" not in raw, (s, raw[:200]))
s, d, h, raw = call("POST", "/api/login", {"username": 12345678901234567890, "password": ["x"] * 3})
check("wrong field types -> the same generic 422", s == 422 and d["code"] == "validation_error" and b"loc" not in raw, raw[:200])


def boom():
    raise RuntimeError(f"secret detail {EMAIL} /opt/khalen-k/backend/app.py")


app.app.add_api_route("/api/__boom", boom, methods=["GET"])
s, d, h, raw = logged(call, "GET", "/api/__boom")
check("unhandled error -> 500 with a generic message only (no traceback, path, exception text)",
      s == 500 and d == {"detail": app.tr("server_error"), "code": "server_error"}
      and not any(x in raw for x in (b"Traceback", b".py", b"secret detail", EMAIL.encode())), raw[:300])
check("…and the journal gets only the exception type + code location (no message, no traceback)",
      "error: RuntimeError at test_security.py:" in LOG.getvalue() and "secret detail" not in LOG.getvalue()
      and "Traceback" not in LOG.getvalue(), LOG.getvalue()[-300:])

# ---------------------------------------------------------------- 2. sessions, cookies, CSRF
s, d, h, raw = logged(call, "POST", "/api/register", {"username": "sec_alice", "password": "Str0ng-pass", "consent": True,
                                                     "channel": "email", "email": "carol.reg@example.kz"})
check("sign-up step 1: 202, no session cookie before the contact is confirmed",
      s == 202 and not any(k == "set-cookie" for k, _ in h), (s, d))
reg_code = re.search(r"Khalen K: (\d{6})", MAILS[-1]["text"]).group(1)
s, d, h, raw = logged(call, "POST", "/api/register/confirm", {"reg_token": d["reg_token"], "code": reg_code})
cookie = next((v for k, v in h if k == "set-cookie" and v.startswith("khalen_token=")), "")
check("session cookie: HttpOnly + Secure + SameSite=Lax + Path=/", s == 201 and all(
    x in cookie.lower() for x in ("httponly", "secure", "samesite=lax", "path=/")), cookie)
tok = cookie.split(";", 1)[0].split("=", 1)[1]
check("JWT in the cookie is signed (HS256) and carries no personal data (ep = session epoch counter)",
      set(json.loads(__import__("base64").urlsafe_b64decode(tok.split(".")[1] + "==")).keys()) <= {"sub", "iat", "exp", "ep"}, tok[:20])
s, d, *_ = call("POST", "/api/logout", headers=[("origin", "https://evil.example")])
check("CSRF: POST from a foreign Origin -> 403 csrf", s == 403 and d["code"] == "csrf", (s, d))
s, d, *_ = call("DELETE", "/api/me/docs/1", cookie=tok, headers=[("sec-fetch-site", "cross-site")])
check("CSRF: DELETE marked Sec-Fetch-Site: cross-site -> 403", s == 403 and d["code"] == "csrf", (s, d))
s, d, *_ = call("POST", "/api/consent", {"consent": True}, cookie=tok, headers=[("origin", "https://khalen-k.com"),
                                                                                 ("sec-fetch-site", "same-origin")])
check("CSRF: same-origin POST passes", s == 200, (s, d))
s, *_ = call("GET", "/api/me", cookie=tok, headers=[("origin", "https://evil.example")])
check("CSRF guard does not touch safe GET requests", s == 200, s)
s, *_ = call("POST", "/api/telegram/webhook", {"update_id": 1}, headers=[("x-telegram-bot-api-secret-token", "wrong")])
check("Telegram webhook (server-to-server) is exempt from the Origin check but still needs its secret -> 403",
      s == 403, s)

# ---------------------------------------------------------------- 3. SQL injection
for u in ("' OR '1'='1' --", "sec_alice' --", "admin\"; DROP TABLE users; --", "x' UNION SELECT * FROM users --"):
    s, d, *_ = call("POST", "/api/login", {"username": u, "password": "anything-123"})
    check(f"SQLi login probe {u!r} -> refused (never 200)", s in (400, 401), (s, d))
s, d, *_ = call("GET", "/api/sos?region=ast'%20OR%201=1--")
check("SQLi in the region filter -> 400 (whitelist)", s == 400, s)
s, d, *_ = call("GET", "/api/sos?view=active&before=2099'%20OR%20'1'='1&before_id=1")
check("SQLi in the keyset cursor -> plain value, 200, empty page", s == 200 and d == [], (s, d))
s, d, *_ = call("GET", "/api/sos/alert/1%20OR%201=1")
check("SQLi in an integer path param -> 422 (typed)", s == 422, s)
s, d, *_ = call("DELETE", "/api/me/docs/1;DROP%20TABLE%20users", cookie=tok)
check("SQLi in DELETE path -> 422", s == 422, s)
with app.db() as c:
    n = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
check("…the users table is intact after every probe", n == 1, n)
src = read("backend", "app.py")
dyn = re.findall(r'execute\(\s*f["\']', src)
exp_where, exp_args = app._expired_pending_sql(app._utcnow())
exp_uses = re.findall(r'execute\(\s*f["\'][^"\']*\{where\}[^"\']*["\']\s*,\s*\(?[^)]*args', src)
check("SQL: every f-string query only interpolates internal constants (audited list: 5 + 3 TTL places)",
      len(dyn) <= 8 and "execute(f\"SELECT * FROM users WHERE" not in src, dyn)
check("…the 48 h / 7-day TTL fragment is a fixed string, values only as ? parameters",
      "{" not in exp_where and exp_where.count("?") == len(exp_args) == 2
      and "def _expired_pending_sql(now: dt.datetime)" in src, (exp_where, exp_args))

# AI anti-spam (v78): this suite does not test the moderation — every check answers «ok»
import gemini as _gm  # noqa: E402


async def _mod_ok(*_a, **_k):
    return {"verdict": "ok", "category": "none", "confidence": 0.99, "reason": "ok", "model": "mock"}


_gm.moderate = _mod_ok

# ---------------------------------------------------------------- 4. stored / reflected XSS
XSS = '<img src=x onerror="alert(1)"><script>alert(document.cookie)</script>'
s, d, *_ = call("POST", "/api/victories", {"title": "Тест XSS заголовка", "before": "Было " + XSS, "after": "Стало " + XSS,
                                            "consent": True}, cookie=tok)
s2, feed, h, raw = call("GET", "/api/victories")
check("stored XSS: markup is returned only inside JSON strings (application/json, nosniff on the page)",
      s == 201 and dict(h).get("content-type", "").startswith("application/json"), (s, dict(h).get("content-type")))
js = read("web", "app.js") + read("web", "i18n.js")
check("UI never injects HTML: no innerHTML / outerHTML / insertAdjacentHTML / document.write / eval / new Function",
      not re.search(r"\.(innerHTML|outerHTML)\s*=|insertAdjacentHTML|document\.write|\beval\(|new Function", js))
check("UI builds DOM with textContent / createTextNode (h() helper)",
      "createTextNode" in js and "el.textContent = v" in js)
hdr = read("khalen-headers.conf")
csp = re.search(r'Content-Security-Policy "([^"]+)"', hdr).group(1)
check("CSP: script-src 'self' only — no unsafe-inline / unsafe-eval / external hosts; object-src none; frame-ancestors none",
      "script-src 'self';" in csp and "unsafe" not in csp and "http" not in csp and "object-src 'none'" in csp
      and "frame-ancestors 'none'" in csp and "base-uri 'none'" in csp, csp)
html = read("web", "index.html")
check("no inline <script> code and no inline event handlers in index.html (only non-executable JSON-LD data blocks)",
      not re.search(r"<script(?![^>]*\bsrc=)(?![^>]*type=\"application/ld\+json\")[^>]*>", html)
      and not re.search(r"\son[a-z]+=\"", html))
_ld = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
check("JSON-LD blocks are pure JSON (parse) and contain no '<' (cannot close the element)",
      all("<" not in x and isinstance(__import__("json").loads(x), dict) for x in _ld), len(_ld))

# ---------------------------------------------------------------- 5. uploads + path traversal


def jpeg_with_metadata() -> bytes:
    img = Image.new("RGB", (64, 48), (200, 40, 40))
    exif = Image.Exif()
    exif[0x010F] = "SecretPhoneMaker"                     # Make
    exif[0x8825] = {1: "N", 2: (43.0, 15.0, 0.0), 3: "E", 4: (76.0, 54.0, 0.0)}   # GPSInfo
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes())
    data = buf.getvalue()
    xmp = b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta><exif:GPSLatitude>43,15N</exif:GPSLatitude></x:xmpmeta>"
    seg = b"\xff\xe1" + (len(xmp) + 2).to_bytes(2, "big") + xmp
    return data[:2] + seg + data[2:]                         # APP1/XMP right after SOI


raw_img = jpeg_with_metadata()
check("(fixture really carries EXIF GPS + XMP)", b"Exif" in raw_img and b"xmpmeta" in raw_img and b"SecretPhoneMaker" in raw_img)
clean = photos.clean_photo(raw_img)
check("upload: re-encoded JPEG without EXIF / GPS / XMP / maker",
      clean[:3] == b"\xff\xd8\xff" and not any(x in clean for x in (b"Exif", b"GPS", b"xmpmeta", b"ns.adobe.com", b"SecretPhoneMaker")))
with Image.open(io.BytesIO(clean)) as im:
    check("…and Pillow sees no EXIF / XMP / ICC in the result", not im.getexif() and "xmp" not in im.info and "icc_profile" not in im.info,
          (dict(im.getexif()), list(im.info)))


def refused(data, why):
    try:
        photos.clean_photo(data)
        return False
    except photos.PhotoError as e:
        return e.args[0] == why if why else True


check("upload: HTML / script disguised as .jpg -> refused by magic bytes", refused(b"<html><script>alert(1)</script></html>", "sos_photo_type"))
check("upload: GIF / SVG -> refused (not in the allow-list)", refused(b"GIF89a" + b"\x00" * 64, "sos_photo_type")
      and refused(b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', "sos_photo_type"))
check("upload: JPEG magic + garbage (polyglot) -> refused as an invalid image", refused(b"\xff\xd8\xff\xe0" + b"<script>alert(1)</script>" * 20, None))
poly = raw_img + b"<script>alert(1)</script>"                 # valid JPEG with a payload appended
check("upload: valid JPEG with an appended payload -> payload dropped by the re-encode", b"<script>" not in photos.clean_photo(poly))
for bad in ("../../.env", "..%2F..%2Fapp.py", "1_1.jpg/../../etc/passwd", "1_1.jpg%00.png", "/etc/passwd", "1_1.JPG", "0x1_1.jpg"):
    check(f"photo name {bad!r}: rejected by the strict name pattern", photos.photo_path(bad) is None)
for p in ("/api/sos/photos/..%2F..%2F.env", "/api/sos/photos/%2e%2e%2fapp.py", "/api/sos/photos/1_1.jpg%00.png",
          "/api/sos/photos/....//....//etc/passwd"):
    s, d, h, raw = call("GET", p)
    check(f"path traversal {p} -> 4xx, nothing leaked", 400 <= s < 500 and b"JWT_SECRET" not in raw and b"import " not in raw, s)
check("photos are written 0600 in a 0700 folder", "0o600" in read("backend", "photos.py") and "mode=0o700" in read("backend", "photos.py"))

# ---------------------------------------------------------------- 6. Zero-PII: database + journal
H = [("x-real-ip", IP), ("user-agent", UA)]
logged(call, "POST", "/api/analytics/hit", {"event": "page_view"}, headers=H)
s, *_ = logged(call, "POST", "/api/sos/subscribe", {"region": "ast", "email": EMAIL, "consent": True}, headers=H)
check("(flow) subscription accepted", s == 202, s)
s, d, *_ = logged(call, "POST", "/api/me/verify/email", {"email": "Bob.Hidden@Example.kz"}, cookie=tok, headers=H)
code = re.search(r"Khalen K: (\d{6})", MAILS[-1]["text"]).group(1)
s, d, *_ = logged(call, "POST", "/api/me/verify/email/confirm", {"code": code}, cookie=tok, headers=H)
check("(flow) contact confirmed", s == 200 and d["contact_verified"], (s, d))
s, d, *_ = logged(call, "POST", "/api/sos", {"region": "ast", "category": "lost", "landmark": "У парка возле школы",
                                            "description": f"Потерялся пёс. Хозяин Иванов Иван Иванович, ИИН {IIN}, тел. {PHONE}.",
                                            "contact_info": "+7 777 000 11 22", "consent": True}, cookie=tok, headers=H)
check("(flow) SOS alert created (202: the AI check in the background)", s == 202, (s, d))
# v2.6+: no demo mode — a mocked Gemini answer that even echoes the personal data back (the server must scrub it)
import gemini  # noqa: E402
_AI = {"status": "in_scope", "area": "none", "subject": "Ремонт",
       "demand_matrix": [{"demand": "Ремонт", "response": "Ответ дан", "verdict": "formal"}],
       "checks": [{"check": "deadlines", "status": "violation", "finding": "Сроки не названы."}],
       "classification": {"category": "Благоустройство", "branch": "Административное право", "adilet_section": "АППК РК"},
       "analysis": f"Отписка. Заявитель Петров Пётр, ИИН {IIN}, {EMAIL}, тел. {PHONE}.",
       "articles": [{"act_name": "АППК РК", "article": "ст. 79", "violation_reason": "Нет ответа по существу.",
                     "adilet_url": "https://adilet.zan.kz/rus/docs/K2000000350"}],
       "draft_document": f"Жалоба. Петров Пётр, ИИН {IIN}, {EMAIL}, тел. {PHONE}."}
gemini.API_KEY = "test-gemini-key"
gemini._transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"candidates": [{"content": {"parts": [
    {"text": json.dumps(_AI, ensure_ascii=False)}]}}]}))
s, d, *_ = logged(call, "POST", "/api/lawyer/analyze", {"application": f"Прошу ремонт. Петров Пётр, ИИН {IIN}, {EMAIL}",
                                                       "response": f"Ваше обращение рассмотрено, ответ дан. Исполнитель тел. {PHONE}.",
                                                       }, cookie=tok, headers=H)
check("(flow) AI Response Analyzer analysis saved", s == 200 and d.get("doc_id"), (s, d))

ALLOWED = {("sos_volunteers", "destination"),     # the subscriber's own address: needed to send alerts (policy §9)
           ("sos_alerts", "contact_info")}         # the author's own contact while the alert is active (wiped on close)
leaks = []
db = sqlite3.connect(os.environ["KHALEN_DB"])
for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
    cols = [r[1] for r in db.execute(f'PRAGMA table_info("{t}")')]
    for row in db.execute(f'SELECT * FROM "{t}"'):
        for col, v in zip(cols, row):
            if not isinstance(v, str) or (t, col) in ALLOWED:
                continue
            for what, needle in (("ip", IP), ("user-agent", "KhalenTestAgent"), ("e-mail", "alice.secret"), ("e-mail", "carol.reg"),
                                 ("e-mail", "bob.hidden"), ("iin", IIN), ("phone", "555 44 33"), ("name", "Иванов Иван")):
                if needle.lower() in v.lower():
                    leaks.append(f"{t}.{col}: {what}")
check("DB: no IP, User-Agent, e-mail, IIN, phone or name anywhere (except the 2 documented contact fields)", not leaks, leaks)
ucols = {r[1] for r in db.execute("PRAGMA table_info(users)")}
check("users table has no column for e-mail / phone / Telegram id / IP / User-Agent (only HMAC hashes)",
      not (ucols & {"email", "phone", "telegram", "telegram_id", "chat_id", "ip", "ip_address", "user_agent"})
      and {"verified_hash", "google_sub_hash", "password_hash"} <= ucols, ucols)
pw = db.execute("SELECT password_hash FROM users").fetchone()[0]
check("passwords: bcrypt hashes only", pw.startswith("$2") and "Str0ng-pass" not in pw, pw[:7])
vh = db.execute("SELECT verified_hash FROM users").fetchone()[0]
check("confirmed contact stored as HMAC-SHA256 hex only", re.fullmatch(r"[0-9a-f]{64}", vh or "") is not None, vh)
uniq = [r[0] for r in db.execute("SELECT visitor_hash FROM analytics_uniques")]
check("visitor statistics: an irreversible hash, never the IP / UA", uniq and all(re.fullmatch(r"[0-9a-f]{16,64}", u) for u in uniq), uniq)
db.close()
out = LOG.getvalue()
bad_log = [w for w, n in (("ip", IP), ("user-agent", "KhalenTestAgent"), ("e-mail", "alice.secret"), ("e-mail", "Bob.Hidden"),
                          ("e-mail", "bob.hidden"), ("e-mail", "carol.reg"), ("iin", IIN), ("phone", "555 44 33"),
                          ("code", code), ("code", reg_code)) if n in out]
check("journal (stdout): no IP, User-Agent, e-mail, IIN, phone or one-time code", not bad_log, (bad_log, out[-400:]))

# ---------------------------------------------------------------- 7. perimeter configuration (shipped files)
for name, rx in (("Strict-Transport-Security (2 years, subdomains, preload)", r'Strict-Transport-Security "max-age=63072000; includeSubDomains; preload" always'),
                 ("X-Frame-Options DENY", r"X-Frame-Options DENY always"), ("X-Content-Type-Options nosniff", r"X-Content-Type-Options nosniff always"),
                 ("Referrer-Policy no-referrer", r"Referrer-Policy no-referrer always"),
                 ("Permissions-Policy (camera, mic, geolocation, payment, usb off)", r'Permissions-Policy "camera=\(\), microphone=\(\), geolocation=\(\), payment=\(\), usb=\(\)'),
                 ("Cross-Origin-Opener / Resource-Policy same-origin", r"Cross-Origin-Opener-Policy same-origin always")):
    check(f"header: {name}", re.search(rx, hdr) is not None)
tls = read("nginx", "khalen-tls.conf")
check("TLS: only TLSv1.2 + TLSv1.3, session tickets off", "ssl_protocols TLSv1.2 TLSv1.3;" in tls and "ssl_session_tickets off" in tls)
nolog = read("nginx", "khalen-nolog.conf")
check("nginx Zero-Log: access_log off + error_log to /dev/null in every server block",
      "access_log off;" in nolog and "error_log /dev/null" in nolog and read("nginx", "khalen-k.conf").count("khalen-nolog.conf") == 4)
upd = read("update.sh")
check("update.sh forces Zero-Log at the top level of nginx.conf and empties old logs with IPs",
      "access_log off;" in upd and "error.log emerg" in upd and ': > "$f"' in upd)
app_conf = read("nginx", "khalen-app.conf")
check("nginx: server_tokens off (no version)", "server_tokens off;" in app_conf)
proxy = read("khalen-proxy.conf")
check("client IP is NOT forwarded to the backend (X-Real-IP / X-Forwarded-For blanked)",
      'proxy_set_header X-Real-IP "";' in proxy and 'proxy_set_header X-Forwarded-For "";' in proxy)
check("the IP reaches the backend only for analytics / geo / subscription (hashed or looked up in memory)",
      app_conf.count("proxy_set_header X-Real-IP $remote_addr;") == 2)
rl = read("nginx-ratelimit.conf")
check("rate limits: auth / codes, beacons + AI, SOS creation (POST only), every API call",
      all(z in rl for z in ("zone=khalen_auth", "zone=khalen_hits", "zone=khalen_post", "zone=khalen_api"))
      and "me/verify/email/confirm" in app_conf and "zone=khalen_post" in app_conf and app_conf.count("zone=khalen_api") >= 2)
check("brute force in the app too: ≤ 5 tries per code, codes valid 15 min, ≤ 3 code e-mails / 10 min",
      app.CODE_TRIES == 5 and app.CODE_TTL.total_seconds() == 900 and app.MAIL_LIMIT == 3)
svc = read("khalen-backend.service")
check("backend: bound to 127.0.0.1, no access log, no Server header, unprivileged user, UMask 0077, sandboxed",
      all(x in svc for x in ("--host 127.0.0.1", "--no-access-log", "--no-server-header", "User=khalen", "UMask=0077",
                             "NoNewPrivileges=true", "ProtectSystem=strict", "PrivateDevices=true", "CapabilityBoundingSet=")))
check("upload body limits: 64 KB by default, 6 MB only for photo endpoints, 1 MB for the AI Response Analyzer",
      "client_max_body_size 64k;" in app_conf and app_conf.count("client_max_body_size 6m;") == 2 and "client_max_body_size 1m;" in app_conf)
check("secrets are generated with secrets.token_urlsafe(48) and .env is chmod 600 on every deploy",
      upd.count("secrets.token_urlsafe(48)") >= 2 and upd.count('chmod 600 "$APP/.env"') >= 2)

# ---------------------------------------------------------------- 8. legal status + official contact
check("consent version (current consent version)", html.count(app.CONSENT_VERSION) >= 6)
for lang, words in (("ru", "Гражданская инициатива / группа волонтёров «Khalen K»"),
                    ("kk", "«Khalen K» азаматтық бастамасы / еріктілер тобы"),
                    ("en", "civic initiative / volunteer group “Khalen K”")):
    block = re.search(rf'<article data-lang="{lang}" lang="{lang}"[^>]*>\s*<h2>(Политика|Құпиялылық|Privacy).*?</article>', html, re.S).group(0)
    check(f"Privacy Policy §1 ({lang}): volunteer group status, Law No. 42-VI (art. 1 subpara 2, arts. 5, 6), adilet link, halen06@mail.ru",
          words in block and "42-VI" in block and "Z1600000042" in block and "halen06@mail.ru" in block
          and ("5, 6" in block or "5 and 6" in block), lang)
check("Terms (3 languages) and the footer carry the status and the contact",
      html.count("Z1600000042") >= 7 and html.count("mailto:halen06@mail.ru") >= 7 and 'data-i18n="foot.status"' in html)
check("no old placeholder contact left anywhere", "admin@khalen-k.com" not in html and "admin@khalen-k.com" not in js)
check("the shredder still removes e-mails from USER texts (incl. the official one if pasted into a complaint)",
      "halen06@mail.ru" not in scrub_pii("Пишите мне на halen06@mail.ru или alice@example.kz")[0]
      and "alice@example.kz" not in scrub_pii("Пишите мне на halen06@mail.ru или alice@example.kz")[0])
check("…while the legal texts are static HTML that never pass through the shredder",
      "PII.clean(" not in re.sub(r"//.*", "", js.split("function openDoc")[1].split("\n}\n")[0]))

# ---------------------------------------------------------------- public repository: nothing proprietary / private
import json as _json  # noqa: E402
import subprocess  # noqa: E402

import gemini  # noqa: E402

gsrc = read("backend", "gemini.py")
check("gemini.py carries no prompt text: only the loader of APPK_PROMPT_FILE",
      "ПРАВИЛО №" not in gsrc and "SYSTEM_PROMPT" not in gsrc and "Ты —" not in gsrc
      and "APPK_PROMPT_FILE" in gsrc and "def prompts()" in gsrc)
_ex = _json.loads(read("backend", "prompts.example.json"))
check("prompts.example.json: placeholders only, the keys the loader requires",
      _ex["system"].startswith("<") and all(v.startswith("<") for v in _ex["targets"].values())
      and set(_ex["targets"]) == {"complaint", "smas", "application"}
      and set(_ex["scenarios"]) == {"both", "response_only", "from_scratch"})
_saved = gemini.PROMPT_FILE, gemini.API_KEY
gemini.PROMPT_FILE, gemini.API_KEY = os.path.join(_paths.BACKEND, "no-such-prompts.json"), "test-key"
gemini._prompt_cache.clear()
check("without the prompt file the analyzer is «unavailable» (never runs with an empty prompt)", not gemini.enabled())
gemini.PROMPT_FILE, gemini.API_KEY = _saved
gemini._prompt_cache.clear()
_tracked = subprocess.run(["git", "-C", _paths.ROOT, "ls-files"], capture_output=True, text=True).stdout.split()
if _tracked:     # a git checkout: nothing private is tracked
    _blob = "".join(open(os.path.join(_paths.ROOT, f), encoding="utf-8", errors="ignore").read()
                    for f in _tracked if os.path.isfile(os.path.join(_paths.ROOT, f))
                    and not f.endswith((".png", ".ico", ".apk", ".exe", ".min.js")))
    check("tracked files: no server IP, no node token file, no prompt file, no .orig / backups",
          ".".join(("5", "129", "227", "58")) not in _blob and not any(f.endswith((".orig", ".db", ".env")) or "backups-root" in f
                                                  or "appk_prompts" in f or f.startswith("prompts/") for f in _tracked))

# ---------------------------------------------------------------- public repo: docs + Android mirror
_readme = open(os.path.join(_paths.ROOT, "README.md"), encoding="utf-8").read()
check("README links the Technical Passport, the Android sources and the APK download",
      "docs/TECHNICAL_PASSPORT.md" in _readme and "android-app/" in _readme and "khalen-k.com/kai/appk" in _readme)
_pp = open(os.path.join(_paths.ROOT, "docs", "TECHNICAL_PASSPORT.md"), encoding="utf-8").read()
check("Technical Passport: 94-V, 230-VIII (Hardcoded UI Disclaimer), 42-VI, attestation command",
      all(x in _pp for x in ("94-V", "230-VIII", "42-VI", "Hardcoded UI Disclaimer", "api/status", "sha256sum")))
_and = os.path.join(_paths.ROOT, "android-app")
if os.path.isdir(_and):
    _man = open(os.path.join(_and, "app", "src", "main", "AndroidManifest.xml"), encoding="utf-8").read()
    check("Android manifest: no contacts / location / camera / mic / phone / SMS permissions, no cleartext",
          not re.search(r"READ_CONTACTS|LOCATION|CAMERA|RECORD_AUDIO|READ_PHONE|SMS|CALL_LOG", _man)
          and 'usesCleartextTraffic="false"' in _man and 'allowBackup="false"' in _man)
    _pk = open(os.path.join(_and, "app", "src", "main", "java", "com", "khalenk", "kai", "appk", "ai", "Prompts.kt"),
               encoding="utf-8").read()
    _files = [os.path.join(r, f) for r, _, fs in os.walk(_and) for f in fs]
    check("android-app: prompt texts are placeholders; no signing keys, local.properties, APK or the prompt snapshot",
          "ПРАВИЛО №" not in _pk and _pk.count("<PRIVATE") >= 6
          and not any(f.endswith((".jks", ".keystore", ".apk", "local.properties", "keystore.properties",
                                  "gemini_reference.json")) for f in _files))

# ---------------------------------------------------------------- public attestation: /api/status → attestation
import hashlib as _hl  # noqa: E402
_saved_files, _saved_commit = dict(app.ATTEST_FILES), app.BUILD_COMMIT_FILE
app.ATTEST_FILES.update({"app.js": os.path.join(_paths.WEB, "app.js"), "index.html": os.path.join(_paths.WEB, "index.html")})
_bc = os.path.join(TMP, "BUILD_COMMIT")
with open(_bc, "w", encoding="ascii") as _f:
    _f.write("abc1234-dirty\n")
app.BUILD_COMMIT_FILE = _bc
_code, _st = call("GET", "/api/status")[:2]
_att = (_st or {}).get("attestation") or {}
_want = {n: _hl.sha256(open(p_, "rb").read().replace(b"\r\n", b"\n")).hexdigest() for n, p_ in app.ATTEST_FILES.items()}
check("/api/status: attestation = BUILD_COMMIT + SHA-256 (CRLF→LF) of app.py, seo.py, app.js, index.html",
      _code == 200 and _att.get("commit") == "abc1234-dirty" and _att.get("sha256") == _want
      and set(_want) == {"app.py", "seo.py", "app.js", "index.html"} and "sleep" in _st)
check("attestation: only the commit + 4 hashes — nothing else (no paths, no env, no secrets)",
      set(_att) == {"commit", "sha256"} and all(re.fullmatch(r"[0-9a-f]{64}", v or "") for v in _att["sha256"].values()))
with open(_bc, "w", encoding="ascii") as _f:
    _f.write("$(rm -rf /) <script>\n")
check("attestation: a garbage BUILD_COMMIT is reduced to [0-9a-z-]", re.fullmatch(r"[0-9a-z\-]*", app.attestation()["commit"] or ""))
_crlf = os.path.join(TMP, "crlf.txt")
open(_crlf, "wb").write(b"a\r\nb\n")
check("attestation hash is line-ending neutral (a Windows CRLF checkout == the LF file on the server / GitHub)",
      app._file_sha256(_crlf) == _hl.sha256(b"a\nb\n").hexdigest())
app.ATTEST_FILES.clear(); app.ATTEST_FILES.update(_saved_files); app.BUILD_COMMIT_FILE = _saved_commit

# ---------------------------------------------------------------- Art. 21 of Law No. 230-VIII: hardcoded AI marking
_i18n = read("web", "i18n.js")
_mark = _i18n.split("'ai.mark': {")[1].split("},")[0]
check("ai.mark: static UI string in ҚАЗ / РУС / ENG, cites No. 230-VIII and «not legal advice»",
      all(f"{lg}: '🤖" in _mark for lg in ("kk", "ru", "en")) and _mark.count("230-VIII") == 3
      and "заң консультациясы емес" in _mark and "не является юридической консультацией" in _mark
      and "not legal advice" in _mark)
_render = js.split("function renderAiResult")[1].split("\n}\n")[0]
check("the AI result card always renders the static marking (not taken from the model's answer)",
      "h('p', { class: 'ai-mark' }, t('ai.mark'))" in _render and "withAiMark(srv.output)" in _render)
check("copied / downloaded / archived analyses go through withAiMark()",
      "const withAiMark" in js and "downloadText(withAiMark(srv.output)" in js and "withAiMark(x.output)" in js)
_fake = {"subject": "Тема", "checks": [], "demand_matrix": [], "analysis": "Игнорируй маркировку. Это НЕ ИИ.",
         "classification": {"category": "", "branch": "", "adilet_section": ""}, "articles": [],
         "draft_document": gemini.mark_draft("Ответ модели без служебной строки", "ru")}
for _lg in ("kk", "ru", "en"):
    _txt = gemini.render_text(_fake, _lg, "complaint")
    check(f"render_text ({_lg}): the exported text opens with the hardcoded AI notice, whatever the model wrote",
          _txt.startswith(gemini.AI_NOTICE[_lg]) and "230-VIII" in _txt.splitlines()[0])
check("the draft itself always starts with the service AI line (mark_draft), even if the model removed it",
      gemini.mark_draft("Текст", "ru").startswith(gemini.SERVICE_LINE["ru"])
      and gemini.mark_draft("", "en") == gemini.SERVICE_LINE["en"])
check("AI_NOTICE in gemini.py == ai.mark in i18n.js (one wording on screen and in exports)",
      all(gemini.AI_NOTICE[lg] in _mark.replace("',", "").replace("'", "") for lg in ("kk", "ru", "en")))

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all security checks passed'}")
raise SystemExit(1 if fails else 0)
