"""SOS «rescue photo report»: an alert can be closed ONLY with 1–2 photos + text (≥ 10 chars),
EXIF/GPS wiped, PII scrubbed, «Before → After» feed, admin deletion, files removed from disk on
expiry / account deletion. Real ASGI app on a throw-away DB: python test_reports.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import base64
import io
import json
import os
import tempfile
from urllib.parse import urlencode

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"), "GEOIP_PATH": "/nonexistent.mmdb"})
import httpx  # noqa: E402
from PIL import Image  # noqa: E402

import app  # noqa: E402
import mailer  # noqa: E402
import photos  # noqa: E402
from messages import MESSAGES  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []
PHOTO_DIR = photos.PHOTO_DIR
mailer._transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"id": "m"}))
mailer.RESEND_API_KEY = ""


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
    return uid, app._issue_token(app.Response(), uid)


def data_url(blob, mime="image/jpeg"):
    return f"data:{mime};base64,{base64.b64encode(blob).decode()}"


def jpeg_with_gps(size=(2400, 1800), color=(30, 160, 90)):
    img = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[0x010F] = "SecretPhoneMaker"
    exif[0x0110] = "SecretModel X"
    exif[0xA431] = "SERIAL-777"
    gps = exif.get_ifd(0x8825)
    gps[1], gps[2] = "N", (51.0, 10.0, 0.0)
    gps[3], gps[4] = "E", (71.0, 26.0, 0.0)   # Astana
    buf = io.BytesIO()
    img.save(buf, "JPEG", exif=exif.tobytes(), quality=70)
    return buf.getvalue()


def ru(key, **kw):
    return MESSAGES[key]["ru"].format(**kw)


def volunteer(uid):
    """Make the account a registry volunteer: confirmed e-mail (HMAC in users) + a confirmed subscription
    with the same e-mail — the only way (besides khalen) to close alerts with a photo report."""
    email = f"vol{uid}@volunteers.example"
    with app.db() as c:
        c.execute("UPDATE users SET contact_verified = 1, verified_channel = 'email', verified_hash = ? WHERE id = ?",
                  (app.contact_hash("email", email), uid))
        c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at) "
                  "VALUES ('ast', 'email', ?, 'self', 1, ?, ?)", (email, f"u{uid}", app._now_iso()))


author, t_author = user("rep_author")
helper, t_helper = user("rep_helper")
spam, t_spam = user("rep_spam")
for _uid in (author, helper, spam):
    volunteer(_uid)
with app.db() as c:
    admin_id = c.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, last_reset_date, "
                         "created_at, is_admin) VALUES ('khalen','khalen','!',0,?,?,1)", (app._today(), app._now_iso())).lastrowid
t_admin = app._issue_token(app.Response(), admin_id)
base = {"region": "ast", "category": "injured", "landmark": "Остановка у ТЦ", "description": "Собака хромает, нужна помощь",
        "contact_info": "+7 701 111 22 33", "consent": True}
src = jpeg_with_gps()

# AI anti-spam (v78): this suite does not test the moderation — every check answers «ok»
import gemini as _gm  # noqa: E402


async def _mod_ok(*_a, **_k):
    return {"verdict": "ok", "category": "none", "confidence": 0.99, "reason": "ok", "model": "mock"}


_gm.moderate = _mod_ok
good_text = "Отвезли в клинику, лапу перевязали"


_n_alert = [0]


def new_alert(tok, with_photo=True):
    _n_alert[0] += 1                     # a different text each time: the same text twice is flood
    s, d, _ = call("POST", "/api/sos", {**base, "description": "Собака хромает, нужна помощь, " + "абвгдежзиклмнопрстуфхцчшщэюя"[_n_alert[0] % 28] * 3,
                                        "photos": [data_url(jpeg_with_gps(color=(200, 50, 50)))] if with_photo else []}, tok)
    assert s in (201, 202), (s, d)       # 201 the administrator, 202 anyone else (AI check in the background)
    return d["id"]


a1 = new_alert(t_author)

# ---------------------------------------------------------------- closing without a report is impossible
s, d, _ = call("POST", f"/api/sos/{a1}/resolve", None, t_author)
check("old one-click close -> 410 «only with a photo report»", s == 410 and d["detail"] == ru("sos_report_required"), (s, d))
s, d, _ = call("POST", f"/api/sos/{a1}/report", {"text": good_text, "photos": []}, t_author)
check("report without photos -> 400", s == 400 and d["detail"] == ru("sos_report_photo_required"), (s, d))
s, d, _ = call("POST", f"/api/sos/{a1}/report", {"text": good_text}, t_author)
check("report with no «photos» field -> 400", s == 400 and d["detail"] == ru("sos_report_photo_required"), (s, d))
s, d, _ = call("POST", f"/api/sos/{a1}/report", {"text": "  ок   всё ", "photos": [data_url(src)]}, t_author)
check("report text < 10 characters -> 400", s == 400 and d["detail"] == ru("sos_report_text"), (s, d))
s, d, _ = call("POST", f"/api/sos/{a1}/report", {"text": good_text, "photos": [data_url(src)] * 3}, t_author)
check("3 photos -> 400", s == 400 and d["detail"] == ru("sos_photo_count", n=2), (s, d))
s, d, _ = call("POST", f"/api/sos/{a1}/report", {"text": good_text, "photos": [data_url(b"<svg/>", "image/svg+xml")]}, t_author)
check("not an image -> 400", s == 400 and d["detail"] == ru("sos_photo_type"), (s, d))
s, d, _ = call("POST", f"/api/sos/{a1}/report", {"text": good_text, "photos": [data_url(src)]})
check("guest -> 401", s == 401, (s, d))
s, d, _ = call("POST", "/api/sos/999999/report", {"text": good_text, "photos": [data_url(src)]}, t_author)
check("unknown alert -> 404", s == 404, (s, d))
with app.db() as c:
    st = c.execute("SELECT status, report_text, report_photos_json FROM sos_alerts WHERE id = ?", (a1,)).fetchone()
check("after all refused attempts the alert is still active, nothing stored",
      st["status"] == "active" and st["report_text"] == "" and st["report_photos_json"] == "[]"
      and not any("_r" in n for n in os.listdir(PHOTO_DIR)), dict(st))

# ---------------------------------------------------------------- a volunteer (not the author) closes with a report
s, d, _ = call("GET", "/api/sos?region=ast", cookie=t_helper)
check("signed-in volunteer may close any active alert (can_report)", d and d[0]["can_report"], d)
text = "Забрала Айгерим Нурланова, тел. +7 777 123 45 67 — собака в клинике, всё хорошо"
s, d, _ = call("POST", f"/api/sos/{a1}/report", {"text": text, "photos": [data_url(src), data_url(jpeg_with_gps(color=(9, 9, 200)))]}, t_helper)
check("report with 2 photos -> 200, alert resolved", s == 200 and d["status"] == "resolved" and d["report"], (s, d))
rep = d["report"] or {}
check("report: phone and full name removed by the server shredder",
      "777 123" not in rep.get("text", "") and "Нурланова" not in rep.get("text", "") and "[ТЕЛЕФОН_СКРЫТО]" in rep.get("text", ""), rep)
check("report: resolved_at set, not by the author", rep.get("resolved_at") and rep.get("by_author") is False, rep)
check("author's contact hidden after closing", d["contact_info"] is None and not d["can_report"], d)
files = sorted(n for n in os.listdir(PHOTO_DIR) if n.startswith(f"{a1}_"))
check("report photos saved as {id}_r1/_r2.jpg next to the alert photo", files == [f"{a1}_1.jpg", f"{a1}_r1.jpg", f"{a1}_r2.jpg"], files)
r1 = os.path.join(PHOTO_DIR, f"{a1}_r1.jpg")
raw = open(r1, "rb").read()
img = Image.open(io.BytesIO(raw))   # from bytes: no open file handle (Windows)
check("report photo: EXIF / GPS / device data wiped", b"Exif" not in raw and not img.getexif()
      and all(x not in raw for x in (b"SecretPhoneMaker", b"SecretModel", b"SERIAL-777")))
check("report photo: re-encoded JPEG ≤ 1280 px", img.format == "JPEG" and max(img.size) == 1280, img.size)
with app.db() as c:
    row = c.execute("SELECT * FROM sos_alerts WHERE id = ?", (a1,)).fetchone()
check("DB: report_text, report_photos_json, resolved_at, report_user_id",
      row["report_text"] == rep.get("text") and json.loads(row["report_photos_json"]) == [f"{a1}_r1.jpg", f"{a1}_r2.jpg"]
      and row["resolved_at"] and row["report_user_id"] == helper, dict(row))
check("Zero-PII: the author's contact is wiped from the DB on closing", row["contact_info"] == "" and "701 111" not in json.dumps(dict(row)), row["contact_info"])
s, body, h = call("GET", f"/api/sos/photos/{a1}_r1.jpg")
check("report photo served as image/jpeg", s == 200 and h.get("content-type") == "image/jpeg" and body == raw, (s, h))
for evil in [f"{a1}_r3.jpg", f"{a1}_rr1.jpg", f"{a1}_x1.jpg", f"..%2F{a1}_r1.jpg"]:
    s, _, _ = call("GET", f"/api/sos/photos/{evil}")
    check(f"GET {evil!r} -> 404", s == 404, s)

s, d, _ = call("POST", f"/api/sos/{a1}/report", {"text": good_text, "photos": [data_url(src)]}, t_author)
check("second report on a closed alert -> 409", s == 409 and d["detail"] == ru("sos_report_closed"), (s, d))

# ---------------------------------------------------------------- feeds: active vs «Before → After»
s, act, _ = call("GET", "/api/sos?region=ast&view=active", cookie=t_helper)
s2, reps, _ = call("GET", "/api/sos?region=ast&view=reports", cookie=t_helper)
check("active feed no longer lists the closed alert", all(a["id"] != a1 for a in act), act)
card = next((a for a in reps if a["id"] == a1), None)
check("reports feed: Before (photo + description) and After (report photos + text)",
      card and card["photos"] and card["description"] and len(card["report"]["photos"]) == 2 and card["report"]["text"], card)
check("reports feed: no contacts at all, even for signed-in users", card and card["contact_info"] is None, card)
s, d, _ = call("GET", "/api/sos?view=everything")
check("unknown view -> 400", s == 400, s)

# ---------------------------------------------------------------- rate limit
for i in range(app.SOS_REPORTS_PER_DAY):
    aid = new_alert(t_admin, with_photo=False)
    s, d, _ = call("POST", f"/api/sos/{aid}/report", {"text": good_text, "photos": [data_url(src)]}, t_spam)
extra = new_alert(t_admin, with_photo=False)
s, d, _ = call("POST", f"/api/sos/{extra}/report", {"text": good_text, "photos": [data_url(src)]}, t_spam)
check(f"{app.SOS_REPORTS_PER_DAY + 1}th report within 24 h -> 429", s == 429 and d["detail"] == ru("sos_report_limit", n=app.SOS_REPORTS_PER_DAY), (s, d))
with app.db() as c:
    check("…and that alert stays active", c.execute("SELECT status FROM sos_alerts WHERE id = ?", (extra,)).fetchone()[0] == "active")

# ---------------------------------------------------------------- no time limit: nothing older than 7 days is deleted
s, d, _ = call("POST", "/api/sos", {**base, "description": "Кошка под машиной, нужна помощь",
                                    "photos": [data_url(src)]}, t_author)   # the author's 2nd alert today
active_old = d["id"]
legacy = new_alert(t_admin)                                  # a «resolved» row from before photo reports existed
OLD = "2000-01-01T00:00:00+00:00"
with app.db() as c:
    c.execute("UPDATE sos_alerts SET status = 'resolved', contact_info = '+7 700 111 11 11' WHERE id = ?", (legacy,))
    c.execute("UPDATE sos_alerts SET created_at = ?, expires_at = ? WHERE id IN (?, ?, ?)", (OLD, OLD, a1, active_old, legacy))
res = app.sos_cleanup()
with app.db() as c:
    ids = {r[0] for r in c.execute("SELECT id FROM sos_alerts")}
    arch = c.execute("SELECT * FROM sos_alerts WHERE id = ?", (a1,)).fetchone()
    act_row = c.execute("SELECT * FROM sos_alerts WHERE id = ?", (active_old,)).fetchone()
    leg_row = c.execute("SELECT * FROM sos_alerts WHERE id = ?", (legacy,)).fetchone()
check("cleanup KEEPS an ACTIVE alert older than 7 days (row + photo on disk)",
      act_row is not None and os.path.exists(os.path.join(PHOTO_DIR, f"{active_old}_1.jpg")), (res, ids))
check("…with its contact (still active, still needs help)", act_row is not None and act_row["contact_info"] == base["contact_info"], act_row and dict(act_row))
s, d, _ = call("GET", f"/api/sos/photos/{active_old}_1.jpg")
check("…and its photo is still served", s == 200, s)
s, act, _ = call("GET", "/api/sos?view=active", cookie=t_helper)
check("…and it is still in the active feed", any(a["id"] == active_old for a in act), act)
check("cleanup keeps any closed row too, but wipes its contact", leg_row is not None and leg_row["contact_info"] == "", leg_row and dict(leg_row))
check("cleanup KEEPS the closed alert with a photo report (archive) in the DB", arch is not None and arch["status"] == "resolved", ids)
check("…and keeps all its photos on disk (alert + report)",
      all(os.path.exists(os.path.join(PHOTO_DIR, n)) for n in (f"{a1}_1.jpg", f"{a1}_r1.jpg", f"{a1}_r2.jpg")), os.listdir(PHOTO_DIR))
check("…without any contact_info", arch is not None and arch["contact_info"] == "", arch and arch["contact_info"])
s, body, h = call("GET", f"/api/sos/photos/{a1}_r1.jpg")
s1, _, _ = call("GET", f"/api/sos/photos/{a1}_1.jpg")
check("archive photos (Before and After) are still served long after 7 days", s == 200 and s1 == 200 and body == raw, (s, s1))
s, reps, _ = call("GET", "/api/sos?view=reports")
check("archive record still in the «Rescue photo reports» feed, contact None",
      any(a["id"] == a1 and a["contact_info"] is None for a in reps), reps)
s, act, _ = call("GET", "/api/sos?view=active")
check("…and not in the active feed", all(a["id"] != a1 for a in act), act)

# a contact left in a closed row (e.g. a crash mid-closing) is wiped by the cleanup
with app.db() as c:
    c.execute("UPDATE sos_alerts SET contact_info = '+7 700 000 00 00' WHERE id = ?", (a1,))
res = app.sos_cleanup()
with app.db() as c:
    check("cleanup re-wipes any contact on a closed row", c.execute("SELECT contact_info FROM sos_alerts WHERE id = ?", (a1,)).fetchone()[0] == ""
          and res["contacts_wiped"] == 1, res)

# archive paging: newest first, keyset cursor (resolved_at, id) — no card lost or repeated
same = "2026-01-01T10:00:00+00:00"
with app.db() as c:
    for k in range(app.SOS_PAGE + 5):                  # many reports closed in the SAME second
        c.execute("INSERT INTO sos_alerts (user_id, region, category, landmark, description, contact_info, status, created_at, "
                  "expires_at, report_text, resolved_at) VALUES (?, 'kar', 'found', 'x', 'y', '', 'resolved', ?, ?, 'Спасён, всё хорошо', ?)",
                  (admin_id, same, same, same))
seen, cursor, check_sorted = [], "", True
for _ in range(10):
    s, page, _ = call("GET", "/api/sos?view=reports&region=kar" + cursor)
    if not page:
        break
    keys = [(a["report"]["resolved_at"], a["id"]) for a in page]
    check_sorted = check_sorted and keys == sorted(keys, reverse=True) and len(page) <= app.SOS_PAGE
    seen += [a["id"] for a in page]
    cursor = "&" + urlencode({"before": page[-1]["report"]["resolved_at"], "before_id": page[-1]["id"]})
check("archive pages: newest first, 30 per page", check_sorted and len(seen) == app.SOS_PAGE + 5, len(seen))
check("archive paging loses / repeats nothing even within one second", len(set(seen)) == len(seen) == app.SOS_PAGE + 5, len(set(seen)))
s, p1, _ = call("GET", "/api/sos?view=reports&region=kar")
s, p2, _ = call("GET", f"/api/sos?view=reports&region=kar&before={p1[-1]['report']['resolved_at']}&before_id={p1[-1]['id']}")
check("unencoded «+» in the cursor (decoded as a space) still pages correctly", len(p2) == 5, len(p2))
with app.db() as c:
    c.execute("DELETE FROM sos_alerts WHERE region = 'kar'")
    for k in range(app.SOS_PAGE + 7):                         # active alerts never expire -> the active feed is paged too
        c.execute("INSERT INTO sos_alerts (user_id, region, category, landmark, description, contact_info, status, created_at, "
                  "expires_at) VALUES (?, 'kar', 'lost', 'x', 'y', '@c', 'active', ?, '')", (admin_id, same))
seen, cursor = [], ""
for _ in range(10):
    s, page, _ = call("GET", "/api/sos?view=active&region=kar" + cursor)
    if not page:
        break
    seen += [a["id"] for a in page]
    cursor = "&" + urlencode({"before": page[-1]["created_at"], "before_id": page[-1]["id"]})
check("active feed is paged too: 30 + 7, nothing lost or repeated", len(seen) == len(set(seen)) == app.SOS_PAGE + 7, len(seen))
with app.db() as c:
    c.execute("DELETE FROM sos_alerts WHERE region = 'kar'")

# ---------------------------------------------------------------- the administrator removes an archive record
s, d, _ = call("DELETE", f"/api/admin/sos/{a1}/report", None, t_helper)
check("normal user cannot delete reports -> 403", s == 403, s)
s, d, _ = call("DELETE", f"/api/admin/sos/{a1}/report", None, t_admin)
check("admin deletes the archive record -> ALL its photos removed from disk", s == 200 and d["photos_deleted"] == 3
      and not any(n.startswith(f"{a1}_") for n in os.listdir(PHOTO_DIR)), (s, d))
with app.db() as c:
    check("…and the row is gone", c.execute("SELECT COUNT(*) FROM sos_alerts WHERE id = ?", (a1,)).fetchone()[0] == 0)
s, d, _ = call("DELETE", f"/api/admin/sos/{a1}/report", None, t_admin)
check("deleting a record that no longer exists -> 404", s == 404, s)
a_act = new_alert(t_admin)
s, d, _ = call("DELETE", f"/api/admin/sos/{a_act}/report", None, t_admin)
check("«delete report» does not touch an active alert -> 404", s == 404 and os.path.exists(os.path.join(PHOTO_DIR, f"{a_act}_1.jpg")), s)

# ---------------------------------------------------------------- account deletion removes the user's archive data
author2, t_author2 = user("rep_author2")
volunteer(author2)
a2 = new_alert(t_author2)                                   # author2's alert, closed by the helper
s, d, _ = call("POST", f"/api/sos/{a2}/report", {"text": good_text, "photos": [data_url(src)]}, t_helper)
a3 = new_alert(t_helper)                                    # helper's alert, closed by author2
s, d, _ = call("POST", f"/api/sos/{a3}/report", {"text": good_text, "photos": [data_url(src)]}, t_author2)
check("report by_author flag is false for someone else's alert", s == 200 and d["report"]["by_author"] is False, d)
a5 = new_alert(t_author2)
s, d, _ = call("POST", f"/api/sos/{a5}/report", {"text": good_text, "photos": [data_url(src)]}, t_author2)
check("author can close their own alert (by_author)", s == 200 and d["report"]["by_author"] is True, d)
s, d, _ = call("DELETE", "/api/me", None, t_author2)
left = os.listdir(PHOTO_DIR)
with app.db() as c:
    ids = {r[0] for r in c.execute("SELECT id FROM sos_alerts")}
check("account deletion: the user's own archive records + all photos removed",
      s == 200 and a2 not in ids and a5 not in ids and not any(n.startswith((f"{a2}_", f"{a5}_")) for n in left), (ids, left))
check("account deletion: records with reports the user wrote on other alerts removed (photos too)",
      a3 not in ids and not any(n.startswith(f"{a3}_") for n in left), (ids, left))

open(os.path.join(PHOTO_DIR, "424242_r1.jpg"), "wb").write(b"orphan")
os.utime(os.path.join(PHOTO_DIR, "424242_r1.jpg"), (0, 0))
app.sos_cleanup()
check("orphan report files are swept too", not os.path.exists(os.path.join(PHOTO_DIR, "424242_r1.jpg")))

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all SOS report checks passed'}")
raise SystemExit(1 if fails else 0)
