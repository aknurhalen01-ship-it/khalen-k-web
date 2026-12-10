"""IndexNow: tell Bing, Yandex, Seznam, Naver … (api.indexnow.org shares with all of them) that the site's URLs changed.

A standalone CLI. It never runs inside the backend process (nothing is imported from app.py), so it cannot block or
slow the site. Standard library only.

    /opt/khalen-k/backend/venv/bin/python /opt/khalen-k/backend/ping_indexnow.py            # send every sitemap URL
    /opt/khalen-k/backend/venv/bin/python /opt/khalen-k/backend/ping_indexnow.py --dry-run  # show what would be sent
    … ping_indexnow.py --if-changed      # khalen-indexnow.timer (every 6 h): send only if sitemap.xml changed

Steps:
  1. read the CURRENT sitemap.xml from the local backend (127.0.0.1:8000, what Google sees too);
  2. check that https://khalen-k.com/<KEY>.txt answers 200 with exactly the key (IndexNow verifies this file);
  3. POST {host, key, keyLocation, urlList} to https://api.indexnow.org/indexnow; 200 / 202 = accepted.
--if-changed: the SHA-256 of the sitemap is compared with the one of the last ACCEPTED submission (--state file);
same hash -> nothing is sent. The hash is saved only after 200 / 202, so a failed submission is retried next time.
The key is public by design (it is served as a file); it only proves that we own the host."""
import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

HOST = "khalen-k.com"
SITE = f"https://{HOST}"
KEY = "46a79eddf8b09a84a1f13fab631e2efb"
KEY_LOCATION = f"{SITE}/{KEY}.txt"
ENDPOINT = "https://api.indexnow.org/indexnow"
LOCAL_SITEMAP = "http://127.0.0.1:8000/sitemap.xml"
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
UA = "khalen-k-indexnow/1.0"
STATE = "/var/lib/khalen-indexnow/sitemap.sha256"         # systemd StateDirectory=khalen-indexnow


def _get(url: str, timeout: int = 15) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def sitemap_urls(xml_bytes: bytes) -> list[str]:
    """Every <loc> of our own host, in sitemap order, without duplicates."""
    root = ET.fromstring(xml_bytes)
    out: list[str] = []
    for loc in root.iter(NS + "loc"):
        u = (loc.text or "").strip()
        if u.startswith(SITE + "/") and u not in out:
            out.append(u)
    return out


def read_state(path: str) -> str:
    try:
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return ""


def write_state(path: str, digest: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="ascii") as f:
        f.write(digest + "\n")
    os.replace(tmp, path)


def payload(urls: list[str]) -> dict:
    return {"host": HOST, "key": KEY, "keyLocation": KEY_LOCATION, "urlList": urls[:10000]}   # 10 000 = API limit


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="print the request, send nothing")
    ap.add_argument("--sitemap", default=LOCAL_SITEMAP, help=f"sitemap to read (default {LOCAL_SITEMAP})")
    ap.add_argument("--if-changed", action="store_true", help="send only if the sitemap differs from the last accepted one")
    ap.add_argument("--state", default=STATE, help=f"where the last accepted sitemap hash is kept (default {STATE})")
    a = ap.parse_args()

    status, body = _get(a.sitemap)
    if status != 200:
        print(f"sitemap {a.sitemap}: HTTP {status} — nothing sent", file=sys.stderr)
        return 2
    urls = sitemap_urls(body)
    if not urls:
        print("sitemap has no URLs of this host — nothing sent", file=sys.stderr)
        return 2
    digest = hashlib.sha256(body).hexdigest()
    if a.if_changed and read_state(a.state) == digest:
        print(f"sitemap unchanged (sha256 {digest[:12]}…) — nothing sent")
        return 0
    data = payload(urls)
    print(f"{len(urls)} URLs from {a.sitemap} (sha256 {digest[:12]}…)")
    if a.dry_run:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return 0

    status, body = _get(KEY_LOCATION)
    if status != 200 or body.decode("utf-8", "replace").strip() != KEY:
        print(f"key file {KEY_LOCATION}: HTTP {status}, content does not match the key — nothing sent", file=sys.stderr)
        return 3

    req = urllib.request.Request(ENDPOINT, data=json.dumps(data).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            code, text = r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        code, text = e.code, e.read().decode("utf-8", "replace")
    except urllib.error.URLError as e:
        print(f"IndexNow: network error {e.reason}", file=sys.stderr)
        return 4
    print(f"IndexNow {ENDPOINT}: HTTP {code} {text[:300]}".rstrip())
    if code not in (200, 202):
        return 1
    try:
        write_state(a.state, digest)
    except OSError as e:                 # a manual run without the state directory: the submission itself succeeded
        print(f"note: hash not saved ({e})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
