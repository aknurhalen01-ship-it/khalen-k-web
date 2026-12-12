"""SEO add-on (backend/seo.py): /sitemap.xml, pre-rendered /arnur, /victories, /sos/report pages, sleep mode 503,
read-only DB, Zero-PII (no active alerts, no contact_info) and the files around it (robots.txt, index.html, nginx).
Real ASGI app on a throw-away DB: python test_seo.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import json
import os
import re
import sqlite3
import tempfile
import xml.etree.ElementTree as ET

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"),
                   "GEOIP_PATH": "/nonexistent.mmdb", "SEO_WEB_ROOT": _paths.WEB})

import httpx  # noqa: E402

import app  # noqa: E402
import seo  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []
CONTACT = "+7 701 555 44 33 @secret_owner"


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


def get(path, ua="Googlebot/2.1 (+http://www.google.com/bot.html)"):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url="http://test") as c:
            return await c.get(path, headers={"user-agent": ua})
    r = asyncio.run(go())
    return r.status_code, r.text, r.headers


with app.db() as c:
    c.execute("DELETE FROM victories")                 # the starter demo cases are inserted by _init_db
    A1 = c.execute("INSERT INTO arnur_posts (lang, title, body, is_pinned, created_at, updated_at) VALUES "
                   "('ru', 'Манифест Khalen K', 'Зачем появился Khalen K.\n\nКаждый, кто получал отписку <b>акимата</b>.', 1, "
                   "'2026-11-01T10:00:00+00:00', '2026-12-05T09:00:00+00:00')").lastrowid
    A2 = c.execute("INSERT INTO arnur_posts (lang, title, body, is_pinned, created_at, updated_at) VALUES "
                   "('kk', 'Қазақша жазба', 'Мәтін қазақ тілінде.', 0, '2026-11-20T10:00:00+00:00', "
                   "'2026-11-20T10:00:00+00:00')").lastrowid
    V1 = c.execute("INSERT INTO victories (user_id, title, tags, before_text, after_text, created_at, is_demo) VALUES "
                   "(NULL, 'Акимат починил освещение', 'Акимат,Жалоба по АППК', 'Отписка про бюджет.', "
                   "'Фонари поставили за месяц.', '2026-11-15T08:00:00+00:00', 0)").lastrowid
    VD = c.execute("INSERT INTO victories (user_id, title, tags, before_text, after_text, created_at, is_demo) VALUES "
                   "(NULL, 'Демо-пример', '', 'до', 'после', '2026-11-16T08:00:00+00:00', 1)").lastrowid
    S_ACTIVE = c.execute("INSERT INTO sos_alerts (user_id, region, category, landmark, description, contact_info, status, "
                         "created_at, expires_at) VALUES (NULL, 'ala', 'injured', 'Парк Горького', 'Пёс хромает', ?, "
                         "'active', '2026-12-01T10:00:00+00:00', '2099-01-01T00:00:00+00:00')", (CONTACT,)).lastrowid
    S_DONE = c.execute("INSERT INTO sos_alerts (user_id, region, category, landmark, description, contact_info, status, "
                       "created_at, expires_at, report_text, resolved_at) VALUES (NULL, 'ast', 'lost', 'ТРЦ Хан Шатыр', "
                       "'Рыжий кот', ?, 'resolved', '2026-11-01T10:00:00+00:00', '2099-01-01T00:00:00+00:00', "
                       "'Кота вернули хозяину', '2026-11-03T12:00:00+00:00')", (CONTACT,)).lastrowid
    S_NOREP = c.execute("INSERT INTO sos_alerts (user_id, region, category, landmark, description, contact_info, status, "
                        "created_at, expires_at, report_text, resolved_at) VALUES (NULL, 'ast', 'found', 'x', 'y', '', "
                        "'resolved', '2026-11-01T10:00:00+00:00', '2099-01-01T00:00:00+00:00', '', "
                        "'2026-11-02T12:00:00+00:00')").lastrowid

# ---------------------------------------------------------------- 1. sitemap.xml
s, body, h = get("/sitemap.xml")
check("sitemap: 200, application/xml; charset=utf-8", s == 200 and h["content-type"] == "application/xml; charset=utf-8", (s, h.get("content-type")))
try:
    root = ET.fromstring(body.encode())
    locs = {u.find("{http://www.sitemaps.org/schemas/sitemap/0.9}loc").text: u for u in root}
    xml_ok = root.tag == "{http://www.sitemaps.org/schemas/sitemap/0.9}urlset"
except ET.ParseError as e:
    locs, xml_ok = {}, False
    print(e)
S = "https://khalen-k.com"
check("sitemap: valid XML <urlset>", xml_ok, body[:300])
check("sitemap: static pages with priorities 1.0 / 0.9 / 0.8 / 0.8",
      [locs[S + p].find("{http://www.sitemaps.org/schemas/sitemap/0.9}priority").text
       for p in ("/", "/arnur", "/victories", "/sos/reports")] == ["1.0", "0.9", "0.8", "0.8"] if all(
          S + p in locs for p in ("/", "/arnur", "/victories", "/sos/reports")) else False, list(locs))


def lastmod(loc):
    el = locs.get(S + loc)
    lm = el.find("{http://www.sitemaps.org/schemas/sitemap/0.9}lastmod") if el is not None else None
    return lm.text if lm is not None else None


check("sitemap: every Arnur post, lastmod = updated_at", lastmod(f"/arnur/{A1}") == "2026-12-05" and lastmod(f"/arnur/{A2}") == "2026-11-20",
      (lastmod(f"/arnur/{A1}"), lastmod(f"/arnur/{A2}")))
check("sitemap: real victories only (is_demo = 0), lastmod = created_at",
      lastmod(f"/victories/{V1}") == "2026-11-15" and S + f"/victories/{VD}" not in locs)
check("sitemap: closed rescue reports only, lastmod = resolved_at; NO active alert, no record without a report",
      lastmod(f"/sos/report/{S_DONE}") == "2026-11-03" and not any(str(S_ACTIVE) in k.rsplit("/", 1)[-1] for k in locs if "/sos/" in k)
      and S + f"/sos/report/{S_NOREP}" not in locs, [k for k in locs if "/sos/" in k])
check("sitemap: no contact data anywhere", "701 555" not in body and "secret_owner" not in body)

# ---------------------------------------------------------------- 2. pre-rendered pages
s, page, h = get(f"/arnur/{A1}")
check("/arnur/{id}: 200 text/html", s == 200 and h["content-type"].startswith("text/html"), s)
check("…own <title>, description, canonical, Open Graph",
      "<title>Манифест Khalen K · Arnur · Khalen K</title>" in page
      and f'<link rel="canonical" href="https://khalen-k.com/arnur/{A1}">' in page
      and '<meta property="og:title" content="Манифест Khalen K · Arnur · Khalen K">' in page
      and f'<meta property="og:url" content="https://khalen-k.com/arnur/{A1}">' in page
      and '<meta name="description" content="Зачем появился Khalen K. Каждый, кто получал отписку' in page
      and page.count('rel="canonical"') == 1, page[:1500])
main = re.search(r"<main>(.*?)</main>", page, re.S).group(1)
check("…the text is in <main> (paragraphs, user HTML escaped)", f'<article id="seo-page" class="card seo-page" data-route="arnur-post-{A1}">' in main
      and "<h1>Манифест Khalen K</h1>" in main and "<p>Зачем появился Khalen K.</p>" in main
      and "&lt;b&gt;акимата&lt;/b&gt;" in main, main[:600])
check("…the normal app CSS / JS are included and the route for the SPA is passed (meta, CSP-safe)",
      '/app.css?v=' in page and '/app.js?v=' in page and f'<meta name="khalen-route" content="arnur-post-{A1}">' in page
      and "<script>" not in page)
def jsonld(doc):
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', doc, re.S)
    return [json.loads(x) for x in blocks], blocks


lds, raw = jsonld(page)
art = lds[0] if lds else {}
check("…Schema.org Article: headline, dates, inLanguage, author Khalen K",
      len(lds) == 1 and art.get("@type") == "Article" and art.get("headline") == "Манифест Khalen K"
      and art.get("datePublished", "").startswith("2026-") and art.get("dateModified", "").startswith("2026-")
      and art.get("inLanguage") == "ru" and art.get("author", {}).get("name") == "Khalen K"
      and art["author"].get("@type") == "Person" and art["author"].get("sameAs") == ["https://t.me/khalen_k"]
      and art.get("publisher", {}).get("@type") == "Person"
      and art.get("mainEntityOfPage", {}).get("@id") == f"https://khalen-k.com/arnur/{A1}", lds)
check("…JSON-LD escapes < > & (user text cannot close </script>); no executable inline script",
      raw and "<" not in raw[0] and ">" not in raw[0] and "\\u003cb\\u003e" in raw[0]
      and not re.search(r"<script(?![^>]*application/ld\+json)(?![^>]*\bsrc=)", page), raw[:1])
s, page2, _ = get(f"/arnur/{A2}")
check("…a Kazakh post sets <html lang=\"kk\">", s == 200 and '<html lang="kk">' in page2)
s, page, _ = get("/arnur")
check("/arnur: list with links to every post", s == 200 and f'href="/arnur/{A1}"' in page and f'href="/arnur/{A2}"' in page
      and '<link rel="canonical" href="https://khalen-k.com/arnur">' in page)
s, page, _ = get(f"/victories/{V1}")
check("/victories/{id}: before / after text, tags, canonical",
      s == 200 and "<h2>Было</h2><p>Отписка про бюджет.</p>" in page and "Фонари поставили за месяц." in page
      and "Акимат, Жалоба по АППК" in page and f'href="https://khalen-k.com/victories/{V1}"' in page)
s, page, _ = get("/victories")
check("/victories: real stories only", s == 200 and f'href="/victories/{V1}"' in page and "Демо-пример" not in page)
s, page, _ = get(f"/sos/report/{S_DONE}")
check("/sos/report/{id}: category, region, landmark, report text", s == 200 and "Потерялся — Астана" in page
      and "ТРЦ Хан Шатыр" in page and "Кота вернули хозяину" in page)
check("…NO contact_info in the page (Zero-PII)", "701 555" not in page and "secret_owner" not in page)


def more_block(doc):
    m = re.search(r'<nav class="seo-more" aria-label="Читайте также">(.*?)</nav>', doc, re.S)
    return m.group(1) if m else ""


SECTION_LINKS = ('href="/arnur"', 'href="/victories"', 'href="/sos/reports"', 'href="/"')
mb = more_block(page)
check("/sos/report/{id}: «Другие разделы» links every section; no link to an active or report-less alert",
      "<h2>Другие разделы</h2>" in mb and all(x in mb for x in SECTION_LINKS)
      and f'href="/sos/report/{S_ACTIVE}"' not in mb and f'href="/sos/report/{S_NOREP}"' not in mb, mb)
s, page, _ = get(f"/arnur/{A1}")
mb = more_block(page)
check("/arnur/{id}: «Читайте также» links the neighbouring post and the section root, inside <main>",
      "<h2>Читайте также</h2>" in mb and f'href="/arnur/{A2}"' in mb and f'href="/arnur/{A1}"' not in mb
      and all(x in mb for x in SECTION_LINKS)
      and page.index('class="seo-more"') < page.index("</main>"), mb)
s, page, _ = get(f"/victories/{V1}")
mb = more_block(page)
check("/victories/{id}: block present, the demo story is never linked",
      all(x in mb for x in SECTION_LINKS) and "Демо-пример" not in mb and f'href="/victories/{V1}"' not in mb, mb)
s, page, _ = get("/sos/reports")
check("/sos/reports: closed reports only", s == 200 and f'href="/sos/report/{S_DONE}"' in page
      and f'/sos/report/{S_ACTIVE}"' not in page and "701 555" not in page)

def head(path):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app.app), base_url="http://test") as c:
            return await c.head(path)
    r = asyncio.run(go())
    return r.status_code, r.headers


for path in ("/sitemap.xml", "/arnur", f"/arnur/{A1}", "/victories", "/sos/reports", f"/sos/report/{S_DONE}"):
    s, h = head(path)
    check(f"HEAD {path} -> 200 (curl -I)", s == 200 and (h["content-type"].startswith("text/html") or "xml" in h["content-type"]), (s, h.get("content-type")))

# ---------------------------------------------------------------- 3. 404 for what is not public
for path, why in ((f"/arnur/{A2 + 99}", "missing post"), (f"/victories/{VD}", "demo story"),
                  (f"/victories/{V1 + 99}", "missing story"), (f"/sos/report/{S_ACTIVE}", "ACTIVE alert"),
                  (f"/sos/report/{S_NOREP}", "closed without a report"), ("/arnur/abc", "not a number")):
    s, page, _ = get(path)
    check(f"404 for {why} ({path})", s == 404 and "701 555" not in page, s)

# ---------------------------------------------------------------- 4. sleep mode
app.set_sleep(True)
for path in ("/arnur", f"/arnur/{A1}", "/victories", f"/victories/{V1}", "/sos/reports", f"/sos/report/{S_DONE}"):
    s, page, h = get(path)
    check(f"sleep mode: {path} -> 503, Retry-After: 3600, no content", s == 503 and h.get("retry-after") == "3600"
          and "Манифест" not in page and "noindex" in page, (s, h.get("retry-after")))
s, _, _ = get("/api/victories")
check("sleep mode: the existing API gate is unchanged (/api/victories -> 503)", s == 503, s)
s, _, _ = get("/api/sos")
check("…and SOS stays open as before", s == 200, s)
app.set_sleep(False)
s, _, _ = get("/arnur")
check("sleep off -> 200 again", s == 200, s)

# ---------------------------------------------------------------- 5. isolation: read-only DB
conn = seo._ro()
try:
    conn.execute("INSERT INTO settings (key, value) VALUES ('x', 'y')")
    ro = False
except sqlite3.OperationalError as e:
    ro = "readonly" in str(e)
finally:
    conn.close()
check("seo.py opens the database read-only (mode=ro): a write is refused", ro)
src = open(os.path.join(_paths.BACKEND, "seo.py"), encoding="utf-8").read()
check("seo.py imports nothing from app.py and has no write statements",
      not re.search(r"^\s*(import app|from app )", src, re.M)
      and not re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE)\b", src))
app_src = open(os.path.join(_paths.BACKEND, "app.py"), encoding="utf-8").read()
check("app.py: only the router is included", "from seo import seo_router" in app_src and "app.include_router(seo_router)" in app_src)

# ---------------------------------------------------------------- 6. robots.txt, index.html, app.js, nginx, sw.js
robots = open(os.path.join(_paths.WEB, "robots.txt"), encoding="utf-8").read()
check("robots.txt: allow the public sections, disallow api / family-sos / local-ai / m, sitemap link",
      all(x in robots.splitlines() for x in ("User-agent: *", "Allow: /", "Allow: /arnur", "Allow: /victories",
                                             "Allow: /sos/reports", "Disallow: /api/", "Disallow: /family-sos/",
                                             "Disallow: /local-ai/", "Disallow: /m/",
                                             "Sitemap: https://khalen-k.com/sitemap.xml")), robots)
index = open(os.path.join(_paths.WEB, "index.html"), encoding="utf-8").read()
check("index.html: canonical https://khalen-k.com/ + Open Graph inside the seo markers, description kept",
      '<!-- seo:start -->\n<link rel="canonical" href="https://khalen-k.com/">' in index and "<!-- seo:end -->" in index
      and '<meta property="og:url" content="https://khalen-k.com/">' in index and '<meta name="description" content="' in index)
ld_idx = jsonld(index)[0]
types = {n.get("@type") for g in ld_idx for n in g.get("@graph", [g])}
app_ld = next((n for g in ld_idx for n in g.get("@graph", [g]) if n.get("@type") == "SoftwareApplication"), {})
check("index.html: target title / description / og, JSON-LD WebSite + SoftwareApplication (free, Kazakhstan)",
      "<title>Khalen K — личный проект: помощь с обращениями по АППК РК, SOS: Хвостатые, Лента побед и Arnur</title>" in index
      and 'content="Личный некоммерческий проект Khalen K (Казахстан): бесплатная помощь с обращениями' in index
      and '<meta property="og:title" content="Khalen K — личный проект' in index
      and {"WebSite", "SoftwareApplication"} <= types and app_ld.get("offers", {}).get("price") == "0"
      and app_ld.get("areaServed", {}).get("name") == "Казахстан"
      and index.index("application/ld+json") < index.index("<!-- seo:end -->"), types)
for path, want in (("/arnur", "Arnur — инструкции по АППК РК, обжалование отписок eOtinish и манифесты Khalen K"),
                   ("/victories", "Лента побед по АППК РК — реальные примеры обжалования отписок госорганов и исков в СМАС"),
                   ("/sos/reports", "SOS: Хвостатые — фото-отчёты спасения и помощь животным по регионам Казахстана")):
    s, pg, _ = get(path)
    check(f"{path}: target <title>, og:title; the home page JSON-LD is replaced, not repeated",
          f"<title>{want}</title>" in pg and f'<meta property="og:title" content="{want}">' in pg
          and "SoftwareApplication" not in pg, re.findall(r"<title>.*?</title>", pg))
nodes = {n.get("@id"): n for g in ld_idx for n in g.get("@graph", [g])}
person = nodes.get("https://khalen-k.com/#person", {})
check("index.html JSON-LD: Person Khalen K (url, sameAs Telegram) is author / creator / publisher of WebSite and the app",
      person.get("@type") == "Person" and person.get("name") == "Khalen K" and person.get("url") == "https://khalen-k.com"
      and person.get("sameAs") == ["https://t.me/khalen_k"] and "Organization" not in types
      and all(nodes[i].get(k) == {"@id": "https://khalen-k.com/#person"}
              for i in ("https://khalen-k.com/#website", "https://khalen-k.com/#app") for k in ("author", "creator", "publisher")),
      person)

check("index.html footer: real links /arnur, /victories, /sos/reports (data-route for the SPA), translated",
      all(f'<a href="{u}" data-route="{r}" data-i18n="{k}">{t}</a>' in index for u, r, k, t in (
          ("/arnur", "arnur", "foot.arnur", "Инструкции по АППК РК — Arnur"),
          ("/victories", "feed", "foot.victories", "Лента побед по АППК"),
          ("/sos/reports", "sos/reports", "foot.sos", "Фото-отчёты спасения SOS: Хвостатые")))
      and index.index('class="legal-links site-links"') < index.index("</footer>"))
i18n = open(os.path.join(_paths.WEB, "i18n.js"), encoding="utf-8").read()
check("i18n: footer section links in kk / ru / en",
      all(re.search(rf"'{k}': {{ kk: '[^']+', ru: '[^']+', en: '[^']+' }}", i18n)
          for k in ("foot.sections", "foot.arnur", "foot.victories", "foot.sos")))

# ---------------------------------------------------------------- 7. IndexNow
import ping_indexnow  # noqa: E402
key = ping_indexnow.KEY
kf = os.path.join(_paths.WEB, f"{key}.txt")
check("IndexNow: 32-hex key, web/<key>.txt holds exactly the key, keyLocation on the site root",
      re.fullmatch(r"[0-9a-f]{32}", key) is not None and os.path.isfile(kf)
      and open(kf, encoding="utf-8").read().strip() == key
      and ping_indexnow.KEY_LOCATION == f"https://khalen-k.com/{key}.txt", key)
s_, sm, _ = get("/sitemap.xml")
urls = ping_indexnow.sitemap_urls(sm.encode("utf-8"))
pl = ping_indexnow.payload(urls)
check("IndexNow: every sitemap URL goes into urlList (and nothing private)",
      s_ == 200 and urls == re.findall(r"<loc>([^<]+)</loc>", sm) and "https://khalen-k.com/" in urls
      and f"https://khalen-k.com/sos/report/{S_DONE}" in urls and f"https://khalen-k.com/sos/report/{S_ACTIVE}" not in urls
      and pl["host"] == "khalen-k.com" and pl["key"] == key and pl["urlList"] == urls, pl)
src = open(os.path.join(_paths.BACKEND, "ping_indexnow.py"), encoding="utf-8").read()
check("IndexNow: a standalone CLI — not imported by the app, imports nothing from it, stdlib only",
      {m.split(".")[0] for m in re.findall(r"^(?:import|from) ([\w.]+)", src, re.M)}
      <= {"argparse", "hashlib", "json", "os", "sys", "urllib", "xml"}
      and "ping_indexnow" not in open(os.path.join(_paths.BACKEND, "app.py"), encoding="utf-8").read()
      and "api.indexnow.org/indexnow" in src)

# --if-changed: same sitemap -> nothing sent; the hash is stored only after an accepted (200 / 202) submission
import contextlib  # noqa: E402
import io  # noqa: E402
import sys as _sys  # noqa: E402
import urllib.request  # noqa: E402

posts = []
answer = {"code": 202}


class _Resp:
    def __init__(self, code):
        self.status = code

    def read(self):
        return b""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_get(url, timeout=15):
    return (200, current["xml"]) if url.endswith("sitemap.xml") else (200, key.encode())


def fake_urlopen(req, timeout=30):
    posts.append(json.loads(req.data))
    if answer["code"] >= 400:
        raise urllib.error.HTTPError(req.full_url, answer["code"], "err", {}, io.BytesIO(b"bad"))
    return _Resp(answer["code"])


import urllib.error  # noqa: E402
state = os.path.join(tempfile.mkdtemp(), "st", "sitemap.sha256")
current = {"xml": sm.encode("utf-8")}
orig = (ping_indexnow._get, ping_indexnow.urllib.request.urlopen, _sys.argv)
ping_indexnow._get, ping_indexnow.urllib.request.urlopen = fake_get, fake_urlopen


def run():
    _sys.argv = ["ping_indexnow.py", "--if-changed", "--state", state]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return ping_indexnow.main()


try:
    rc1, n1 = run(), len(posts)
    rc2, n2 = run(), len(posts)
    current["xml"] = sm.replace("</urlset>", "<url><loc>https://khalen-k.com/arnur/99999</loc></url></urlset>").encode()
    answer["code"] = 500
    rc3, n3 = run(), len(posts)
    answer["code"] = 200
    rc4, n4 = run(), len(posts)
    rc5, n5 = run(), len(posts)
finally:
    ping_indexnow._get, ping_indexnow.urllib.request.urlopen, _sys.argv = orig
check("IndexNow --if-changed: first run sends, unchanged sitemap is skipped",
      (rc1, n1, rc2, n2) == (0, 1, 0, 1) and posts[0]["urlList"] == urls, (rc1, n1, rc2, n2))
check("IndexNow --if-changed: a changed sitemap is sent; after a failure (500) it is retried, then skipped",
      (rc3, n3, rc4, n4, rc5, n5) == (1, 2, 0, 3, 0, 3) and "https://khalen-k.com/arnur/99999" in posts[-1]["urlList"],
      (rc3, n3, rc4, n4, rc5, n5))
svc = open(os.path.join(_paths.ROOT, "deploy", "systemd", "khalen-indexnow.service"), encoding="utf-8").read()
tmr = open(os.path.join(_paths.ROOT, "deploy", "systemd", "khalen-indexnow.timer"), encoding="utf-8").read()
check("systemd: oneshot as user khalen with --if-changed and StateDirectory; timer every 6 hours, persistent",
      "Type=oneshot" in svc and "User=khalen" in svc and "ping_indexnow.py --if-changed" in svc
      and "StateDirectory=khalen-indexnow" in svc and "ProtectSystem=strict" in svc
      and "OnCalendar=*-*-* 00/6:17:00" in tmr and "Persistent=true" in tmr and "WantedBy=timers.target" in tmr)

js = open(os.path.join(_paths.WEB, "app.js"), encoding="utf-8").read()
check("app.js: clean paths -> hash routes, hash still wins, address rewritten, back/forward handled, pre-render removed",
      all(x in js for x in ("function pathRoute(path)", "location.hash.slice(1) || pathRoute(location.pathname)",
                            "function syncUrl(key)", "closest('a[data-route]')", "history.replaceState(history.state, '', target)",
                            "window.addEventListener('popstate'", "window.addEventListener('hashchange', route);",
                            "const seoPage = () => document.getElementById('seo-page');", "seoDone();\n  feedItems = r.data;",
                            "!seoPage()) $('#arnur-list')", "healthState = seoPage() ? 'checking'", "`${location.origin}/arnur/${p.id}`")))
vhost = open(os.path.join(_paths.NGINX, "sites-available", "khalen-k"), encoding="utf-8").read()
vhost = vhost[vhost.index("server_name khalen-k.com;"):]          # the site's own server block
check("nginx: only the SEO paths go to the backend, the app include stays",
      all(f"location {x}" in vhost for x in ("= /sitemap.xml", "= /arnur", "^~ /arnur/", "= /victories", "^~ /victories/",
                                              "= /sos/reports", "^~ /sos/report/"))
      and "include /etc/nginx/khalen-app.conf;" in vhost and "location / " not in vhost and "location /api/" not in vhost)
sw = open(os.path.join(_paths.WEB, "sw.js"), encoding="utf-8").read()
check("sw.js: only the home page refreshes the offline shell", "if (url.pathname === '/' && res.ok)" in sw)

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all SEO checks passed'}")
raise SystemExit(1 if fails else 0)
