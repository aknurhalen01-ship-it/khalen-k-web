"""Self-check for nickname change (Zero-PII) against a throw-away database: python test_username.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import os
import sqlite3
import tempfile

tmp = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(tmp, "test.db"), "JWT_SECRET": "x" * 48})
import app  # noqa: E402
from fastapi import HTTPException  # noqa: E402

app._init_db()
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


# --- validation
for nick in ["Қыран-2026", "Arman_kz", "Айгүл ҚЫЗЫ".lower(), "Ninja.Cat", "Ұлы Дала 7", "Ерлан"]:
    check(f"accepts {nick!r}", status_of(lambda n=nick: app.validate_nickname(n)) == 200)
for nick, why in [("ab", "too short"), ("x" * 33, "too long"), ("<b>hi</b>", "HTML"), ("ник!", "special char"),
                  ("850101300123", "IIN"), ("Arman 850101 300123", "IIN with spaces"), ("87011234567", "phone"),
                  ("ivan.petrov.mail.ru", "e-mail/site"), ("ivan gmail", "mail word"),
                  ("Ахметов Ерлан", "full name"), ("Сериков А.Н.", "surname + initials"),
                  ("123 456", "no letters"), ("admin", "reserved"), ("citizen_abc123", "reserved prefix")]:
    check(f"rejects {why}: {nick!r}", status_of(lambda n=nick: app.validate_nickname(n)) == 400)
check("collapses spaces", app.validate_nickname("  Дала   қыраны ") == "Дала қыраны")
check("rejects two capitalised words (looks like Имя Фамилия)", status_of(lambda: app.validate_nickname("Дала Қыраны")) == 400)

# --- change flow
uid_a, _ = app.google_user("sub-a")
uid_b, _ = app.google_user("sub-b")
check("Google account starts as citizen_", row(uid_a)["username"].startswith("citizen_"))

prof = app.change_username(app.NicknameIn(username="Қыран-2026"), row(uid_a))
check("change returns the new nickname", prof["username"] == "Қыран-2026")
check("new nickname is what a reload (/api/me) shows", app.me(row(uid_a))["username"] == "Қыран-2026")
check("cooldown reported in profile", prof["username_next_change_at"] is not None)

check("same nickname, other case (Cyrillic) -> 409",
      status_of(lambda: app.change_username(app.NicknameIn(username="ҚЫРАН-2026"), row(uid_b))) == 409)
check("second change within 5 minutes -> 429",
      status_of(lambda: app.change_username(app.NicknameIn(username="Дала қыраны"), row(uid_a))) == 429)
check("setting the current nickname again is a no-op (200)",
      status_of(lambda: app.change_username(app.NicknameIn(username="Қыран-2026"), row(uid_a))) == 200)

# after the cooldown the user may change again
with app.db() as conn:
    conn.execute("UPDATE users SET username_changed_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (uid_a,))
check("change allowed again after cooldown",
      app.change_username(app.NicknameIn(username="Дала қыраны"), row(uid_a))["username"] == "Дала қыраны")
check("old nickname is free again",
      app.change_username(app.NicknameIn(username="қыран-2026"), row(uid_b))["username"] == "қыран-2026")

# password accounts log in with the (new) nickname, case-insensitively
from fastapi import Response  # noqa: E402
with app.db() as conn:                 # as a confirmed sign-up creates it (flow: test_register.py)
    app.create_account(conn, "pwuser", app.bcrypt.hashpw(b"Str0ng-pass", app.bcrypt.gensalt(4)).decode())
with app.db() as conn:
    uid_p = conn.execute("SELECT id FROM users WHERE username = 'pwuser'").fetchone()["id"]
app.change_username(app.NicknameIn(username="Бүркіт"), row(uid_p))
check("login with new Cyrillic nickname (other case)",
      status_of(lambda: app.login(app.Credentials(username="БҮРКІТ", password="Str0ng-pass"), Response())) == 200)
check("old login no longer works",
      status_of(lambda: app.login(app.Credentials(username="pwuser", password="Str0ng-pass"), Response())) == 401)

conn = sqlite3.connect(os.environ["KHALEN_DB"])
check("username_lc filled for every user", conn.execute("SELECT COUNT(*) FROM users WHERE username_lc IS NULL").fetchone()[0] == 0)
conn.close()

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all nickname checks passed'}")
raise SystemExit(1 if fails else 0)
