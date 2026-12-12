"""Self-check for admin rights and Zero-PII analytics against a throw-away database: python test_admin.py"""
import asyncio
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import os
import sqlite3
import tempfile

tmp = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(tmp, "test.db"), "JWT_SECRET": "x" * 48,
                   "ANALYTICS_SALT": "a" * 64})
import app  # noqa: E402
from fastapi import HTTPException, Response  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []


def check(name, ok):
    print(("OK  " if ok else "FAIL"), name)
    if not ok:
        fails.append(name)


def status_of(fn):
    try:
        fn()
        return 200
    except HTTPException as e:
        return e.status_code


def row(uid):
    with app.db() as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def daily(metric):
    with app.db() as conn:
        r = conn.execute("SELECT count FROM analytics_daily WHERE date = ? AND metric = ?",
                         (app._today(), metric)).fetchone()
    return r["count"] if r else 0


# --- admin account: «khalen» cannot be registered through the public form
check("public registration of «khalen» is refused",
      status_of(lambda: app._validate(app.Credentials(username="khalen", password="Str0ng-pass1", consent=True))) == 400)
check("… also in other case («KHALEN»)",
      status_of(lambda: app._validate(app.Credentials(username="KHALEN", password="Str0ng-pass1", consent=True))) == 400)

# create it the way /root/set-admin-password.sh does, plus a normal user
with app.db() as conn:
    admin_id = conn.execute("INSERT INTO users (username, username_lc, password_hash, daily_requests_used, "
                            "last_reset_date, created_at, is_admin) VALUES ('khalen','khalen','!',0,?,?,1)",
                            (app._today(), app._iso(app._utcnow()))).lastrowid
with app.db() as conn:                 # as a confirmed sign-up creates it (flow: test_register.py)
    app.create_account(conn, "regular1", app.bcrypt.hashpw(b"Str0ng-pass1", app.bcrypt.gensalt(4)).decode())
with app.db() as conn:
    user_id = conn.execute("SELECT id FROM users WHERE username_lc = 'regular1'").fetchone()["id"]
    # someone tries to self-promote by flipping the flag in the DB
    conn.execute("UPDATE users SET is_admin = 1 WHERE id = ?", (user_id,))
app._init_db()   # restart: rights are recomputed from the login
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)

check("/api/me says is_admin=true for khalen", app.me(row(admin_id))["is_admin"] is True)
check("/api/me says is_admin=false for others", app.me(row(user_id))["is_admin"] is False)
check("a flipped is_admin flag on another login is reset on start", row(user_id)["is_admin"] == 0)
for name, fn in [("stats", lambda u: app.admin_stats(app.admin_user(u))),
                 ("users", lambda u: app.admin_users(app.admin_user(u))),
                 ("victories", lambda u: app.admin_victories(app.admin_user(u)))]:
    check(f"/api/admin/{name}: 403 for a normal user", status_of(lambda f=fn: f(row(user_id))) == 403)
    check(f"/api/admin/{name}: 200 for khalen", status_of(lambda f=fn: f(row(admin_id))) == 200)

check("khalen cannot change the nickname (403)",
      status_of(lambda: app.change_username(app.NicknameIn(username="Кто-то другой"), row(admin_id))) == 403)
check("nobody can take «khalen» as a nickname",
      status_of(lambda: app.change_username(app.NicknameIn(username="Khalen"), row(user_id))) == 400)

# --- analytics
reg_before = daily("registrations")
with app.db() as conn:
    app.create_account(conn, "regular2", app.bcrypt.hashpw(b"Str0ng-pass2", app.bcrypt.gensalt(4)).decode())
check("registration is counted", daily("registrations") == reg_before + 1)

app.record_hit("page_views", "203.0.113.7", "UA-1")
app.record_hit("page_views", "203.0.113.7", "UA-1")      # same visitor again
app.record_hit("page_views", "198.51.100.9", "UA-2")
check("page views counted (3)", daily("page_views") == 3)
check("unique visitors counted once per visitor (2)", daily("unique_visitors") == 2)
app.record_hit("ai_analyses", "203.0.113.7", "UA-1")
check("AI analyses counted", daily("ai_analyses") == 1)

conn = sqlite3.connect(os.environ["KHALEN_DB"])
dump = "\n".join(str(r) for t in ("analytics_daily", "analytics_uniques", "users")
                 for r in conn.execute(f"SELECT * FROM {t}"))
check("no IP address and no User-Agent anywhere in the database",
      "203.0.113.7" not in dump and "198.51.100.9" not in dump and "UA-1" not in dump)
hashes = [r[0] for r in conn.execute("SELECT visitor_hash FROM analytics_uniques")]
check("only 64-hex visitor hashes are stored", len(hashes) == 2 and all(len(x) == 64 for x in hashes))
conn.execute("INSERT INTO analytics_uniques VALUES ('2000-01-01', 'old')")
conn.commit()
conn.close()
app.record_hit("page_views", "192.0.2.1", "UA-3")
with app.db() as c:
    check("visitor hashes older than 7 days are purged",
          c.execute("SELECT COUNT(*) FROM analytics_uniques WHERE date = '2000-01-01'").fetchone()[0] == 0)

st = app.admin_stats(app.admin_user(row(admin_id)))
check("stats: today matches counters", st["today"]["page_views"] == 4 and st["today"]["unique_visitors"] == 3)
check("stats: 14 daily rows, newest first", len(st["days"]) == 14 and st["days"][0]["date"] == app._today())
check("stats: users total", st["users_total"] == 3)

users = app.admin_users(app.admin_user(row(admin_id)))
check("users list has no personal fields",
      all(set(u) == {"id", "username", "auth_method", "created_at", "requests_today", "is_admin"} for u in users))

# moderation
# AI anti-spam (v78): this suite does not test the moderation — every check answers «ok»
_gm = app.gemini


async def _mod_ok(*_a, **_k):
    return {"verdict": "ok", "category": "none", "confidence": 0.99, "reason": "ok", "model": "mock"}


_gm.moderate = _mod_ok

vid = asyncio.run(app.add_victory(app.VictoryIn(title="Тестовая победа", before="0123456789 было",
                                                after="0123456789 стало", consent=True), row(user_id)))["id"]
check("victory posted is counted", daily("victories_posted") == 1)
check("admin can delete a victory", app.admin_delete_victory(vid, app.admin_user(row(admin_id)))["deleted"])
check("deleting it again -> 404",
      status_of(lambda: app.admin_delete_victory(vid, app.admin_user(row(admin_id)))) == 404)

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all admin/analytics checks passed'}")
raise SystemExit(1 if fails else 0)
