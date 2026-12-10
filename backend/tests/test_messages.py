"""Self-check for localised API messages: python test_messages.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import os
import re
import tempfile

os.environ.update({"KHALEN_DB": os.path.join(tempfile.mkdtemp(), "t.db"), "JWT_SECRET": "x" * 48})
import app  # noqa: E402
from fastapi import HTTPException, Response  # noqa: E402
from messages import LANG, LANGS, MESSAGES, pick_lang, tr  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []


def check(name, ok):
    print(("OK  " if ok else "FAIL"), name)
    if not ok:
        fails.append(name)


# every message exists in every language with the same placeholders
for key, entry in MESSAGES.items():
    langs_ok = all(entry.get(l, "").strip() for l in LANGS)
    ph = {l: sorted(re.findall(r"\{(\w+)\}", entry.get(l, ""))) for l in LANGS}
    check(f"{key}: kk/ru/en present, same placeholders", langs_ok and ph["kk"] == ph["ru"] == ph["en"])

# every tr("…") used in app.py has a catalogue entry
src = open(os.path.join(os.path.dirname(app.__file__), "app.py"), encoding="utf-8").read()
used = set(re.findall(r'tr\("(\w+)"', src))
check(f"all {len(used)} keys used in app.py exist", used <= set(MESSAGES))

check("X-Lang wins", pick_lang("kk", "en-US") == "kk")
check("Accept-Language fallback", pick_lang(None, "en-GB,en;q=0.9") == "en")
check("unknown -> ru", pick_lang("de", "fr") == "ru")


def detail(lang, fn):
    token = LANG.set(lang)
    try:
        fn()
        return None
    except HTTPException as e:
        return e.detail
    finally:
        LANG.reset(token)


weak = lambda: app._validate(app.Credentials(username="tester1", password="12345", consent=True))  # noqa: E731
check("Kazakh message", detail("kk", weak) == MESSAGES["pw_short"]["kk"])
check("English message", detail("en", weak) == MESSAGES["pw_short"]["en"])
check("Russian message", detail("ru", weak) == MESSAGES["pw_short"]["ru"])
token = LANG.set("en")
check("placeholders are filled", tr("victory_limit", n=3) == "You can publish no more than 3 victories per day")
LANG.reset(token)

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all message checks passed'}")
raise SystemExit(1 if fails else 0)
