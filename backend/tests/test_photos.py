"""SOS photos: upload, EXIF/GPS wipe, invalid files, decompression bombs, path traversal, deletion
from disk (expiry, account deletion, admin). Real ASGI app on a throw-away DB: python test_photos.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import hashlib  # noqa: E402
import asyncio
import base64
import io
import json
import os
import re
import stat
import tempfile

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"), "GEOIP_PATH": "/nonexistent.mmdb"})
import httpx  # noqa: E402
from PIL import Image  # noqa: E402

import app  # noqa: E402
import mailer  # noqa: E402
import photos  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []
PHOTO_DIR = photos.PHOTO_DIR
SENT = []
mailer._transport = httpx.MockTransport(lambda r: (SENT.append(json.loads(r.content)), httpx.Response(200, json={"id": "m"}))[1])
mailer.RESEND_API_KEY = "re_test"


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


async def _call(method, path, body=None, cookie=None):
    raw = json.dumps(body).encode() if body is not None else b""
    p, _, q = path.partition("?")
    headers = [(b"host", b"test"), (b"content-type", b"application/json")]
    if cookie:
        headers.append((b"cookie", f"khalen_token={cookie}".encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": p, "raw_path": p.encode(), "query_string": q.encode(), "root_path": "", "headers": headers,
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
            out["status"], out["headers"] = msg["status"], {k.decode(): v.decode() for k, v in msg["headers"]}
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    await app.app(scope, receive, send)
    return out["status"], out["body"], out.get("headers", {})


def call(method, path, body=None, cookie=None):
    s, raw, h = asyncio.run(_call(method, path, body, cookie))
    try:
        return s, json.loads(raw) if raw else None, h
    except ValueError:
        return s, raw, h


def user(name):
    with app.db() as c:                   # sign-up flow itself: test_register.py
        app.create_account(c, name, app.bcrypt.hashpw(b"Str0ng-pass", app.bcrypt.gensalt(4)).decode())
    with app.db() as c:
        uid = c.execute("SELECT id FROM users WHERE username_lc = ?", (name,)).fetchone()["id"]
        c.execute("UPDATE users SET contact_verified = 1, verified_channel = 'email', verified_hash = ? WHERE id = ?",
                  (hashlib.sha256(name.lower().encode()).hexdigest(), uid))          # v89: an SOS alert needs a confirmed contact
    return uid, app._issue_token(app.Response(), uid)


def data_url(blob, mime="image/jpeg"):
    return f"data:{mime};base64,{base64.b64encode(blob).decode()}"


def jpeg_with_gps(size=(3000, 2000)):
    """A photo carrying everything a phone writes: GPS, make/model, serial, date, orientation."""
    img = Image.new("RGB", size, (200, 120, 40))
    exif = Image.Exif()
    exif[0x010F] = "SecretPhoneMaker"        # Make
    exif[0x0110] = "SecretModel X"           # Model
    exif[0x0132] = "2026:11:30 10:00:00"     # DateTime
    exif[0xA431] = "SERIAL-123456"           # BodySerialNumber
    exif[0x0112] = 6                         # Orientation: rotate 90° CW
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2] = "N", (43.0, 15.0, 0.0)  # GPSLatitude 43°15'
    gps[3], gps[4] = "E", (76.0, 55.0, 0.0)  # GPSLongitude 76°55' (Almaty)
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes(), quality=70)
    return buf.getvalue()


def png_rgba():
    buf = io.BytesIO()
    Image.new("RGBA", (400, 300), (0, 128, 255, 120)).save(buf, "PNG")
    return buf.getvalue()


def webp():
    buf = io.BytesIO()
    Image.new("RGB", (640, 480), (10, 200, 10)).save(buf, "WEBP", quality=80)
    return buf.getvalue()


uid, tok = user("photo1")
uid2, tok2 = user("photo2")
with app.db() as c:
    admin_id = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                         "created_at, is_admin) VALUES ('khalen','khalen','!',0,?,?,1)", (app._today(), app._now_iso())).lastrowid
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at) "
              "VALUES ('ala','email','vol@example.org','admin',1,'u1',?)", (app._now_iso(),))
tok_admin = app._issue_token(app.Response(), admin_id)
base = {"region": "ala", "category": "lost", "landmark": "Парк, у входа", "description": "Рыжий кот, ошейник синий",
        "contact_info": "@cat_owner", "consent": True}

src = jpeg_with_gps()

# AI anti-spam (v78): this suite does not test the moderation — every check answers «ok»
import gemini as _gm  # noqa: E402


async def _mod_ok(*_a, **_k):
    return {"verdict": "ok", "category": "none", "confidence": 0.99, "reason": "ok", "model": "mock"}


_gm.moderate = _mod_ok
check("fixture really carries GPS + device EXIF", b"SecretPhoneMaker" in src and Image.open(io.BytesIO(src)).getexif().get_ifd(0x8825))

# ---------------------------------------------------------------- upload + EXIF/GPS wipe
SENT.clear()
s, d, _ = call("POST", "/api/sos", {**base, "photos": [data_url(src), data_url(png_rgba(), "image/png")]}, tok)
check("alert with 2 photos -> 202 (checked in the background)", s == 202, (s, d))
alert_id = d["id"]
s, d, _ = call("GET", f"/api/sos/alert/{alert_id}", None, tok)
check("…published with both photos", s == 200 and len(d["photos"]) == 2, (s, d))
files = sorted(os.listdir(PHOTO_DIR))
check("files saved as {alert_id}_{idx}.jpg", files == [f"{alert_id}_1.jpg", f"{alert_id}_2.jpg"], files)
p1 = os.path.join(PHOTO_DIR, f"{alert_id}_1.jpg")
raw1 = open(p1, "rb").read()
img1 = Image.open(io.BytesIO(raw1))   # from bytes: no open file handle (Windows cannot delete open files)
check("saved file is a real JPEG", img1.format == "JPEG" and img1.mode == "RGB")
check("EXIF completely removed (no Exif block)", b"Exif" not in raw1 and not img1.getexif() and "exif" not in img1.info)
check("GPS removed", not img1.getexif().get_ifd(0x8825))
check("device make/model/serial/date removed", all(x not in raw1 for x in (b"SecretPhoneMaker", b"SecretModel", b"SERIAL-123456", b"2026:11:30")))
check("no ICC / XMP / comments left", not any(k in img1.info for k in ("icc_profile", "xmp", "comment")))
check("long side scaled down to 1280 px", max(img1.size) == 1280, img1.size)
check("orientation applied before stripping (portrait now)", img1.size[1] > img1.size[0], img1.size)
check("file mode 0600 (service user only; photos are served by the API, never read by nginx)",
      not _paths.POSIX_MODES or stat.S_IMODE(os.stat(p1).st_mode) == 0o600, oct(os.stat(p1).st_mode))   # Windows: no POSIX modes
check("re-encoded file is small (< 400 KB)", len(raw1) < 400_000, len(raw1))
check("PNG with transparency -> flattened JPEG", Image.open(io.BytesIO(open(os.path.join(PHOTO_DIR, f"{alert_id}_2.jpg"), "rb").read())).format == "JPEG")
with app.db() as c:
    pj = c.execute("SELECT photos_json FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone()["photos_json"]
check("photos_json lists the file names", json.loads(pj) == [f"{alert_id}_1.jpg", f"{alert_id}_2.jpg"], pj)
mail = SENT[-1] if SENT else {}
body = mail.get("text", "")
check("SOS e-mail text/plain part: no tags, ҚАЗ / РУС / ENG, card link on its own line",
      not re.search(r"<[a-zA-Z/][^>]*>", body)
      and all(x in body for x in ("ҚАЗ · Шұғыл SOS-сигнал", "РУС · Срочный SOS-сигнал", "ENG · Urgent SOS alert"))
      and f"\nhttps://khalen-k.com/#sos/signal/{alert_id}\n" in body and "/api/sos/unsubscribe?token=" in body, mail.keys())
check("SOS e-mail text says the photos are attached (in 3 languages)",
      all(x in body for x in ("Жануардың фотосы хатқа тіркелген (2)", "Фото животного — во вложении к письму (2)",
                              "Photos of the animal are attached to this e-mail (2)")), body[:300])
att = mail.get("attachments") or []
raw = [base64.b64decode(a["content"]) for a in att]
check("SOS e-mail: the alert's 2 photos as INLINE attachments (content_id sos1 / sos2) shown via cid: in the HTML",
      [(a.get("filename"), a.get("content_id")) for a in att] == [("sos1.jpg", "sos1"), ("sos2.jpg", "sos2")]
      and '<img src="cid:sos1"' in mail.get("html", "") and '<img src="cid:sos2"' in mail.get("html", ""),
      [(a.get("filename"), a.get("content_id")) for a in att])
check("SOS e-mail: both html AND text/plain + List-Unsubscribe header",
      mail.get("html") and mail.get("text") and mail.get("headers", {}).get("List-Unsubscribe", "").startswith("<https://khalen-k.com/api/sos/unsubscribe"))
check("…each e-mail photo is a tiny JPEG (≤ 640 px, ≤ 100 KB, no EXIF/GPS) — not the 1280 px file from disk",
      len(raw) == 2 and all(len(b) <= 100 * 1024 and b[:3] == b"\xff\xd8\xff" for b in raw)
      and all(max(Image.open(io.BytesIO(b)).size) <= 640 and not Image.open(io.BytesIO(b)).getexif() for b in raw)
      and raw[0] != open(os.path.join(PHOTO_DIR, f"{alert_id}_1.jpg"), "rb").read(), [len(b) for b in raw])
check("…the whole SOS e-mail stays light (≤ 250 KB including base64)", len(json.dumps(mail)) <= 250 * 1024, len(json.dumps(mail)))

# a big, detailed photo (4000x3000 PNG with fine noise): the e-mail copy still fits ≤ 100 KB, the site copy stays 1280 px
noise = Image.merge("RGB", [Image.effect_noise((4000, 3000), s).convert("L") for s in (40, 70, 100)])
for fmt in ("PNG", "JPEG"):
    buf = io.BytesIO()
    noise.save(buf, fmt, **({"quality": 95} if fmt == "JPEG" else {}))
    site = photos.clean_photo(buf.getvalue())          # what is stored on disk for the site: 1280 px
    mini = photos.email_copy(site)
    check(f"big detailed {fmt} 4000x3000: e-mail copy ≤ 100 KB and ≤ 640 px, site copy stays 1280 px",
          len(mini) <= 100 * 1024 and max(Image.open(io.BytesIO(mini)).size) <= 640
          and max(Image.open(io.BytesIO(site)).size) == 1280 and not Image.open(io.BytesIO(mini)).getexif(),
          (len(buf.getvalue()), len(site), len(mini)))
g = Image.linear_gradient("L")
grad = Image.merge("RGB", [g.resize((3000, 2000)), g.rotate(90).resize((3000, 2000)), Image.new("L", (3000, 2000), 128)])
tmp = io.BytesIO()
grad.save(tmp, "JPEG", quality=95)
mini = photos.email_copy(photos.clean_photo(tmp.getvalue()))
check("typical photo: e-mail copy is 640 px, quality 72, only a few dozen KB", len(mini) <= 65 * 1024
      and max(Image.open(io.BytesIO(mini)).size) == 640, len(mini))
check("…only the alert's photos are read from disk (no report photos, nothing outside the photo dir)",
      app._alert_attachments('["../../etc/passwd", "999_1.jpg"]') == [], "")

s, d, _ = call("POST", "/api/sos", {**base, "photos": [data_url(webp(), "image/webp")]}, tok2)
webp_alert = d["id"]
check("WebP accepted", s == 202 and len(call("GET", f"/api/sos/alert/{webp_alert}", None, tok2)[1]["photos"]) == 1, (s, d))

# ---------------------------------------------------------------- invalid uploads are refused, nothing is stored
before = sorted(os.listdir(PHOTO_DIR))
with app.db() as c:
    n_alerts = c.execute("SELECT COUNT(*) FROM sos_alerts").fetchone()[0]
gif = io.BytesIO(); Image.new("RGB", (10, 10)).save(gif, "GIF")
bomb = io.BytesIO(); Image.new("1", (12000, 12000)).save(bomb, "PNG")      # 144 MP, tiny file
bad = [
    ("3 photos", [data_url(src)] * 3, "sos_photo_count"),
    ("text disguised as .jpg", [data_url(b"hello, I am not an image")], "sos_photo_type"),
    ("SVG", [data_url(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "image/svg+xml")], "sos_photo_type"),
    ("GIF (not allowed)", [data_url(gif.getvalue(), "image/gif")], "sos_photo_type"),
    ("JPEG magic bytes + garbage", [data_url(b"\xff\xd8\xff\xe0" + os.urandom(500))], "sos_photo_invalid"),
    ("PNG header with WebP body (format mismatch)", [data_url(b"\x89PNG\r\n\x1a\n" + webp()[8:])], "sos_photo_invalid"),
    ("decompression bomb 12000×12000", [data_url(bomb.getvalue(), "image/png")], "sos_photo_big"),
    ("file over 2 MB", [data_url(b"\xff\xd8\xff" + os.urandom(2 * 1024 * 1024 + 10))], "sos_photo_big"),
    ("broken base64", ["data:image/jpeg;base64,@@@not-base64@@@"], "sos_photo_invalid"),
]
from messages import MESSAGES  # noqa: E402
for name, ph, key in bad:
    s, d, _ = call("POST", "/api/sos", {**base, "photos": ph}, tok_admin)
    check(f"refused: {name} -> 400", s == 400 and d["detail"] == MESSAGES[key]["ru"].format(n=2), (s, d))
with app.db() as c:
    n_after = c.execute("SELECT COUNT(*) FROM sos_alerts").fetchone()[0]
check("no alert and no file is left after refused uploads", n_after == n_alerts and sorted(os.listdir(PHOTO_DIR)) == before)

# ---------------------------------------------------------------- serving + path traversal
s, body, h = call("GET", f"/api/sos/photos/{alert_id}_1.jpg")
check("GET photo -> 200 image/jpeg + Cache-Control + nosniff",
      s == 200 and h.get("content-type") == "image/jpeg" and "max-age" in h.get("cache-control", "")
      and h.get("x-content-type-options") == "nosniff" and body == raw1, (s, h))
for evil in ["..%2Fapp.py", "%2e%2e%2fapp.py", "1_1.jpg%00.png", "app.py", f"{alert_id}_3.jpg", f"{alert_id}_1.png",
             "999999_1.jpg", "-1_1.jpg", f"{alert_id}_1.jpg.tmp"]:
    s, _, _ = call("GET", f"/api/sos/photos/{evil}")
    check(f"GET photo {evil!r} -> 404", s == 404, s)
s, _, _ = call("GET", "/api/sos/photos/../app.py")
check("raw «../» never reaches a file", s == 404, s)
check("photo_path rejects traversal directly", photos.photo_path("../t.db") is None and photos.photo_path("1_1.jpg/..") is None)

# ---------------------------------------------------------------- deletion from disk
p_webp = os.path.join(PHOTO_DIR, f"{webp_alert}_1.jpg")
with app.db() as c:
    c.execute("UPDATE sos_alerts SET created_at = '2000-01-01T00:00:00+00:00', expires_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (webp_alert,))
res = app.sos_cleanup()
s, _, _ = call("GET", f"/api/sos/photos/{webp_alert}_1.jpg")
check("no time limit: the photo of an alert older than 7 days stays on disk and is served",
      os.path.exists(p_webp) and s == 200, (s, res))

orphan = os.path.join(PHOTO_DIR, "424242_1.jpg")
open(orphan, "wb").write(b"orphan")
app.sos_cleanup()
check("a FRESH file without a record is not swept (may belong to a record being created)", os.path.exists(orphan))
os.utime(orphan, (0, 0))                                    # pretend it is old
app.sos_cleanup()
check("cleanup sweeps orphan files older than a day", not os.path.exists(orphan))
check("photo folder is next to the test DB, never the production one",
      os.path.dirname(PHOTO_DIR) == TMP and not PHOTO_DIR.startswith("/opt/"), PHOTO_DIR)

s, d, _ = call("POST", "/api/sos", {**base, "photos": [data_url(src)]}, tok_admin)
admin_alert = d["id"]
s, d, _ = call("DELETE", f"/api/admin/sos/{admin_alert}", None, tok)
check("normal user cannot delete alerts via admin API -> 403", s == 403, s)
s, d, _ = call("DELETE", f"/api/admin/sos/{admin_alert}", None, tok_admin)
check("admin deletes an alert together with its photo", s == 200 and d["photos_deleted"] == 1
      and not os.path.exists(os.path.join(PHOTO_DIR, f"{admin_alert}_1.jpg")), (s, d))

with app.db() as c:            # photo1 becomes a registry volunteer (only they may close alerts)
    c.execute("UPDATE users SET contact_verified = 1, verified_channel = 'email', verified_hash = ? WHERE id = ?",
              (app.contact_hash("email", "photo1@vol.example"), uid))
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at) "
              "VALUES ('ala', 'email', 'photo1@vol.example', 'self', 1, 'u-photo1', ?)", (app._now_iso(),))
s, d, _ = call("POST", f"/api/sos/{alert_id}/report", {"text": "Кот у ветеринара, всё хорошо", "photos": [data_url(webp(), "image/webp")]}, tok)
check("closed with a photo report: original photos stay listed", s == 200 and d["status"] == "resolved" and len(d["photos"]) == 2
      and len(d["report"]["photos"]) == 1, d)
s, d, _ = call("DELETE", "/api/me", None, tok)
check("account deletion removes the user's alert photos from disk",
      s == 200 and not any(n.startswith(f"{alert_id}_") for n in os.listdir(PHOTO_DIR)), os.listdir(PHOTO_DIR))
with app.db() as c:
    check("…and the alert row", c.execute("SELECT COUNT(*) FROM sos_alerts WHERE id = ?", (alert_id,)).fetchone()[0] == 0)

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all SOS photo checks passed'}")
raise SystemExit(1 if fails else 0)
