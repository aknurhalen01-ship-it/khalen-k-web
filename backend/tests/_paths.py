"""Repository layout for the self-test scripts (they live in backend/tests/ since the 2026-12-10 recovery).

Every test script does `import _paths` first: the backend modules (app, pii, mailer, …) become importable,
and stdout/stderr switch to UTF-8 so Cyrillic / Kazakh output does not crash on a Windows console."""
import os
import sys

TESTS = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(TESTS)
ROOT = os.path.dirname(BACKEND)
WEB = os.path.join(ROOT, "web")
NGINX = os.path.join(ROOT, "deploy", "nginx")

# the real analyzer prompts are proprietary and live only on the server; tests use the placeholder format file
os.environ.setdefault("APPK_PROMPT_FILE", os.path.join(BACKEND, "prompts.example.json"))

if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

POSIX_MODES = os.name == "posix"   # chmod 0600 / 0700 checks only mean something on Linux (the server)
