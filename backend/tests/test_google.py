"""Self-check for Google sign-in (Zero-PII) against a throw-away database: python test_google.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import os
import re
import sqlite3
import tempfile
import time

tmp = tempfile.mkdtemp()
os.environ.update({
    "KHALEN_DB": os.path.join(tmp, "test.db"),
    "JWT_SECRET": "x" * 48,
    "GOOGLE_CLIENT_ID": "test-client.apps.googleusercontent.com",
    "GOOGLE_CLIENT_SECRET": "test-secret",
    "GOOGLE_REDIRECT_URI": "https://khalen-k.com/api/auth/google/callback",
    "GOOGLE_SUB_SALT": "s" * 64,
})
import app  # noqa: E402  (env must be set first)

app._init_db()
fails = []


def check(name, ok):
    print(("OK  " if ok else "FAIL"), name)
    if not ok:
        fails.append(name)


SUB = "109876543210987654321"
NONCE = "nonce-123"
good = {"iss": "https://accounts.google.com", "aud": app.GOOGLE_CLIENT_ID, "exp": time.time() + 300,
        "nonce": NONCE, "sub": SUB, "email": "someone@example.com", "name": "Someone"}

check("valid claims return only sub", app.check_google_claims(dict(good), NONCE) == SUB)
for field, bad in [("iss", "https://evil.example"), ("aud", "other-client"), ("exp", time.time() - 10),
                   ("nonce", "other"), ("sub", "")]:
    try:
        app.check_google_claims({**good, field: bad}, NONCE)
        check(f"rejects bad {field}", False)
    except ValueError:
        check(f"rejects bad {field}", True)

uid1, created1 = app.google_user(SUB)
uid2, created2 = app.google_user(SUB)
uid3, created3 = app.google_user("another-sub")
check("first sign-in creates an account", created1)
check("second sign-in reuses the same account", uid1 == uid2 and not created2)
check("another Google account gets another user", uid3 != uid1 and created3)

conn = sqlite3.connect(os.environ["KHALEN_DB"])
row = conn.execute("SELECT username, password_hash, google_sub_hash, consent_version FROM users WHERE id=?",
                   (uid1,)).fetchone()
dump = "\n".join(str(r) for r in conn.execute("SELECT * FROM users"))
check("login is neutral citizen_XXXXXX", re.fullmatch(r"citizen_[0-9a-f]{6}", row[0]) is not None)
check("no usable password", row[1] == app.NO_PASSWORD)
check("stored hash = HMAC-SHA256(sub, salt)", row[2] == app.google_sub_hash(SUB) and len(row[2]) == 64)
check("raw sub, e-mail and name are nowhere in the users table",
      SUB not in dump and "example.com" not in dump and "Someone" not in dump)
check("consent not given yet (asked after sign-in)", row[3] is None)
check("salt matters: other salt -> other hash",
      app.hmac.new(b"other", SUB.encode(), app.hashlib.sha256).hexdigest() != row[2])
conn.close()

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all Google sign-in checks passed'}")
raise SystemExit(1 if fails else 0)
