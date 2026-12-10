"""Runs every Khalen K self-test script under pytest (each script is a standalone suite with its own
throw-away database): python -m pytest -q backend/tests/pytest_suite.py

Every suite runs with KHALEN_DB / SOS_PHOTO_DIR pointing into a fresh temp dir, and the last check
verifies that the PRODUCTION photo folder was not touched by any test (the tests run on the live
server during update.sh)."""
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

import _paths  # noqa: E402  (backend/ on sys.path)

HERE = os.path.dirname(os.path.abspath(__file__))
SUITES = ["test_pii", "test_google", "test_username", "test_admin", "test_messages", "test_sleep", "test_sos",
          "test_photos", "test_reports", "test_telegram", "test_access", "test_legal", "test_security", "test_register",
          "test_family_sos", "test_seo", "test_smas"]
PROD_PHOTOS = "/opt/khalen-k/data/sos_photos"


def _snapshot(path):
    if not os.path.isdir(path):
        return None
    return sorted((n, os.path.getsize(os.path.join(path, n))) for n in os.listdir(path))


BEFORE = _snapshot(PROD_PHOTOS)


@pytest.mark.parametrize("suite", SUITES)
def test_suite(suite):
    tmp = tempfile.mkdtemp(prefix=f"khalen-{suite}-")
    # TMPDIR: every tempfile.mkdtemp() inside the suite lands in this folder too, so the whole run —
    # throw-away databases with made-up test data included — is removed afterwards (nothing left in /tmp)
    env = {**os.environ, "KHALEN_DB": os.path.join(tmp, "t.db"), "SOS_PHOTO_DIR": os.path.join(tmp, "sos_photos"),
           "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp,           # TEMP/TMP: the same on Windows
           "PYTHONIOENCODING": "utf-8", "PYTHONPATH": _paths.BACKEND}
    try:
        proc = subprocess.run([sys.executable, os.path.join(HERE, f"{suite}.py")], cwd=HERE, env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [line for line in proc.stdout.splitlines() if line.startswith("FAIL")]
    summary = (proc.stdout.strip().splitlines() or ["(no output)"])[-1]
    assert proc.returncode == 0, f"{suite}: {summary}\n" + "\n".join(failed[:20]) + ("\n" + proc.stderr[-2000:] if proc.stderr else "")


def test_photo_dir_follows_the_database():
    """Without SOS_PHOTO_DIR the photo folder is next to the DB in use — never the production one."""
    tmp = tempfile.mkdtemp()
    env = {k: v for k, v in os.environ.items() if k != "SOS_PHOTO_DIR"}
    env["KHALEN_DB"] = os.path.join(tmp, "x.db")
    env["PYTHONPATH"] = _paths.BACKEND
    try:
        out = subprocess.run([sys.executable, "-c", "import photos; print(photos.PHOTO_DIR)"], cwd=HERE, env=env,
                             capture_output=True, text=True, timeout=60).stdout.strip()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert out == os.path.join(tmp, "sos_photos"), out


def test_no_leftovers_in_tmp():
    """Test runs must not leave throw-away databases / photos in /tmp (each suite cleans its own folder)."""
    left = [n for n in os.listdir(tempfile.gettempdir()) if n.startswith("khalen-test_")]
    assert not left, left


def test_production_photos_untouched():
    """No production photo present before the tests may disappear or change. New files are fine:
    the site is live and users keep uploading while update.sh runs the tests."""
    if BEFORE is None:
        return
    now = dict(_snapshot(PROD_PHOTOS) or [])
    lost = [(n, size) for n, size in BEFORE if now.get(n) != size]
    assert not lost, f"tests removed or changed production photos: {lost}"
