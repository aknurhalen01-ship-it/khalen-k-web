"""Self-check for the server-side PII shredder: python test_pii.py
The same cases (pii_cases.json) are run against the browser shredder in app.js."""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import json
import pathlib

from pii import scrub

CASES = json.loads((pathlib.Path(__file__).with_name("pii_cases.json")).read_text(encoding="utf-8"))

fails = 0
for src, want in CASES:
    got, _ = scrub(src)
    ok = got == want
    fails += not ok
    print(("OK  " if ok else "FAIL"), repr(src), "->", repr(got), "" if ok else f"(want {want!r})")
print(f"\n{len(CASES) - fails}/{len(CASES)} passed")
raise SystemExit(1 if fails else 0)
