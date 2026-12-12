"""SEO add-on (isolated): GET /sitemap.xml and pre-rendered public pages for search engines and direct links.

    /arnur, /arnur/{id}            «Arnur» posts
    /victories, /victories/{id}    «Лента побед» (real stories only, is_demo = 0)
    /sos/reports, /sos/report/{id} closed rescue reports (status 'resolved' with a report — never an active alert)

Isolation: nothing from app.py is imported or changed. The database is opened READ-ONLY (mode=ro), only SELECTs.
The page is the normal index.html (same CSS / JS) with its own <title>, description, canonical, Open Graph and the
text inside <main>; <meta name="khalen-route"> tells app.js which section to open (CSP forbids inline scripts).
Schema.org JSON-LD (<script type="application/ld+json">) is a data block: browsers never execute it, so the CSP
script-src 'self' does not apply to it and needs no hash; "<" ">" "&" are escaped as \\u003c etc., so no text can close the tag.
Zero-PII: SOS pages never carry contact_info (not even selected); active alerts are not published at all.
Sleep mode: every page answers 503 + Retry-After: 3600, so no crawler stores the maintenance stub as content.
Roll back: remove the two `seo` lines in app.py and the SEO locations in nginx."""
import datetime as dt
import html
import json
import os
import pathlib
import re
import sqlite3

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, Response

import photos
from regions import REGIONS

seo_router = APIRouter()

SITE = "https://khalen-k.com"
DB_PATH = os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db")
WEB_ROOT = os.environ.get("SEO_WEB_ROOT", "/var/www/html")          # the deployed index.html = the page shell
OG_IMAGE = f"{SITE}/icons/icon-512.png"
AUTHOR_SAME_AS = ["https://t.me/khalen_k"]                         # the author's Telegram channel (links back here)
PERSON = {"@type": "Person", "@id": f"{SITE}/#person", "name": "Khalen K", "url": SITE, "sameAs": AUTHOR_SAME_AS}
LIST_MAX = 200
CATEGORIES = {"injured": "Ранен / нужна помощь", "lost": "Потерялся", "found": "Найден", "adopt": "Ищет дом"}
ARCHIVED = "status = 'resolved' AND report_text != '' AND moderation IN ('ok', 'unchecked')"   # the same condition as the public SOS archive
HTML_HEADERS = {"Cache-Control": "no-cache"}


def _ro() -> sqlite3.Connection:
    """Read-only connection: the file cannot be written, locked for writing or migrated from here."""
    conn = sqlite3.connect(pathlib.Path(DB_PATH).resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def _rows(sql: str, args: tuple = ()) -> list[sqlite3.Row]:
    conn = _ro()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def _sleeping() -> bool:
    try:
        row = _rows("SELECT value FROM settings WHERE key = 'sleep_mode'")
    except sqlite3.Error:
        return False
    return bool(row and row[0]["value"] == "1")


def _day(ts: str | None) -> str:
    return (ts or "")[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", ts or "") else ""


def _date_ru(ts: str | None) -> str:
    try:
        return dt.date.fromisoformat(_day(ts)).strftime("%d.%m.%Y")
    except ValueError:
        return ""


def _snippet(text: str, n: int = 160) -> str:
    s = re.sub(r"\s+", " ", text or "").strip()
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0] + "…"


def _paras(text: str) -> str:
    blocks = [b.strip() for b in re.split(r"\n\s*\n", (text or "").strip()) if b.strip()]
    return "".join(f"<p>{html.escape(b).replace(chr(10), '<br>')}</p>" for b in blocks)


# ---------------------------------------------------------------- the page shell (index.html + SEO head)
_shell_cache: dict = {}


def _shell() -> str:
    path = os.path.join(WEB_ROOT, "index.html")
    mtime = os.path.getmtime(path)
    if _shell_cache.get("mtime") != mtime:
        with open(path, encoding="utf-8") as f:
            _shell_cache.update(mtime=mtime, html=f.read())
    return _shell_cache["html"]


def _jsonld(data: dict) -> str:
    """Schema.org JSON-LD block; the escaping keeps user text from ever closing the <script> element."""
    s = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    s = s.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return f'<script type="application/ld+json">{s}</script>'


def _iso(ts: str | None) -> str:
    return ts if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", ts or "") else _day(ts)


def _page(path: str, title: str, description: str, body: str, route: str, lang: str = "ru",
          og_type: str = "website", ld: dict | None = None) -> HTMLResponse:
    url = SITE + path
    e = html.escape
    head = (f'<link rel="canonical" href="{e(url)}">\n'
            f'<meta property="og:type" content="{og_type}">\n'
            f'<meta property="og:site_name" content="Khalen K">\n'
            f'<meta property="og:title" content="{e(title)}">\n'
            f'<meta property="og:description" content="{e(description)}">\n'
            f'<meta property="og:url" content="{e(url)}">\n'
            f'<meta property="og:image" content="{OG_IMAGE}">\n'
            f'<meta name="twitter:card" content="summary">\n'
            f'<meta name="khalen-route" content="{e(route)}">'
            + (f"\n{_jsonld(ld)}" if ld else ""))
    doc = _shell()
    doc = re.sub(r"<!-- seo:start -->.*?<!-- seo:end -->", lambda _m: f"<!-- seo:start -->\n{head}\n<!-- seo:end -->",
                 doc, count=1, flags=re.S)
    doc = re.sub(r"<title>.*?</title>", lambda _m: f"<title>{e(title)}</title>", doc, count=1, flags=re.S)
    doc = re.sub(r'<meta name="description" content="[^"]*">',
                 lambda _m: f'<meta name="description" content="{e(description)}">', doc, count=1)
    doc = re.sub(r'<html lang="[a-z]+">', f'<html lang="{lang}">', doc, count=1)
    doc = doc.replace("<main>", f'<main>\n<article id="seo-page" class="card seo-page" data-route="{e(route)}">'
                                f'\n{body}\n</article>', 1)
    return HTMLResponse(doc, headers=HTML_HEADERS)


def _guard() -> Response | None:
    """503 during sleep mode — a crawler must not index the maintenance stub as the page."""
    if not _sleeping():
        return None
    return HTMLResponse("<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\"><title>Khalen K — технические "
                        "работы</title><meta name=\"robots\" content=\"noindex\"></head><body><p>Khalen K: идут "
                        "технические работы. Пожалуйста, зайдите позже.</p></body></html>",
                        status_code=503, headers={"Retry-After": "3600", "Cache-Control": "no-store"})


def _nav(active: str) -> str:
    links = [("/arnur", "Arnur"), ("/victories", "Лента побед"), ("/sos/reports", "SOS: Хвостатые — истории спасения")]
    return "<nav aria-label=\"Разделы\"><p>" + " · ".join(
        f'<a href="{p}"{" aria-current=\"page\"" if p == active else ""}>{t}</a>' for p, t in links) + "</p></nav>"


SECTIONS = [("/arnur", "Инструкции по АППК РК — Arnur"), ("/victories", "Лента побед по АППК"),
            ("/sos/reports", "Фото-отчёты спасения SOS: Хвостатые"), ("/", "Khalen K — ИИ-анализатор отписок по АППК РК")]


def _near(table: str, where: str, ts_col: str, cols: str, cur_ts: str, cur_id: int, n: int = 2) -> list:
    """The n newer and n older neighbours of a record (same order as the section list), newest first."""
    newer = _rows(f"SELECT id, {cols} FROM {table} WHERE {where} AND ({ts_col} > ? OR ({ts_col} = ? AND id > ?)) "
                  f"ORDER BY {ts_col} ASC, id ASC LIMIT ?", (cur_ts, cur_ts, cur_id, n))
    older = _rows(f"SELECT id, {cols} FROM {table} WHERE {where} AND ({ts_col} < ? OR ({ts_col} = ? AND id < ?)) "
                  f"ORDER BY {ts_col} DESC, id DESC LIMIT ?", (cur_ts, cur_ts, cur_id, n))
    return list(reversed(newer)) + list(older)


def _more(links: list[tuple[str, str]]) -> str:
    """«Читайте также» (neighbouring records) + «Другие разделы»: a crawler walks the whole site in one visit."""
    li = lambda xs: "".join(f'<li><a href="{html.escape(u)}">{html.escape(t)}</a></li>' for u, t in xs)  # noqa: E731
    return ('<nav class="seo-more" aria-label="Читайте также">'
            + (f"<h2>Читайте также</h2><ul>{li(links)}</ul>" if links else "")
            + f"<h2>Другие разделы</h2><ul>{li(SECTIONS)}</ul></nav>")


# ---------------------------------------------------------------- «Arnur»
@seo_router.api_route("/arnur", methods=["GET", "HEAD"], include_in_schema=False)
def arnur_index():
    if (r := _guard()) is not None:
        return r
    rows = _rows("SELECT id, title, body, created_at FROM arnur_posts "
                 "ORDER BY is_pinned DESC, created_at DESC, id DESC LIMIT ?", (LIST_MAX,))
    items = "".join(f'<li><h2><a href="/arnur/{r["id"]}">{html.escape(r["title"] or "Без названия")}</a></h2>'
                    f'<p><time datetime="{_day(r["created_at"])}">{_date_ru(r["created_at"])}</time> — '
                    f'{html.escape(_snippet(r["body"], 300))}</p></li>' for r in rows)
    body = (f"<h1>Arnur — манифесты и монологи Khalen K</h1>{_nav('/arnur')}"
            f"<ul class=\"seo-list\">{items or '<li>Публикаций пока нет.</li>'}</ul>")
    return _page("/arnur", "Arnur — инструкции по АППК РК, обжалование отписок eOtinish и манифесты Khalen K",
                 "Arnur: инструкции по АППК РК, как обжаловать отписку госоргана через eOtinish и подготовить иск "
                 "в СМАС, манифесты и монологи Khalen K о правах граждан Казахстана.",
                 body, "arnur")


@seo_router.api_route("/arnur/{item_id:int}", methods=["GET", "HEAD"], include_in_schema=False)
def arnur_post(item_id: int):
    if (r := _guard()) is not None:
        return r
    rows = _rows("SELECT id, lang, title, body, created_at, updated_at FROM arnur_posts WHERE id = ?", (item_id,))
    if not rows:
        raise HTTPException(404, "not found")
    p = rows[0]
    title = p["title"] or "Публикация Arnur"
    body = (f"<h1>{html.escape(title)}</h1>{_nav('/arnur')}"
            f'<p class="muted">Khalen K · <time datetime="{_day(p["created_at"])}">{_date_ru(p["created_at"])}</time></p>'
            f"{_paras(p['body'])}")
    near = _near("arnur_posts", "1 = 1", "created_at", "title", p["created_at"], p["id"])
    body += _more([(f"/arnur/{r['id']}", r["title"] or "Публикация Arnur") for r in near] + [("/arnur", "Все публикации Arnur")])
    lang = p["lang"] if p["lang"] in ("kk", "ru", "en") else "ru"
    url = f"{SITE}/arnur/{p['id']}"
    article = {"@context": "https://schema.org", "@type": "Article", "headline": _snippet(title, 110),
               "description": _snippet(p["body"]), "inLanguage": lang,
               "datePublished": _iso(p["created_at"]), "dateModified": _iso(p["updated_at"] or p["created_at"]),
               "author": PERSON, "publisher": PERSON,
               "image": OG_IMAGE, "url": url, "mainEntityOfPage": {"@type": "WebPage", "@id": url}}
    return _page(f"/arnur/{p['id']}", f"{title} · Arnur · Khalen K", _snippet(p["body"]), body,
                 f"arnur-post-{p['id']}", lang, "article", article)


# ---------------------------------------------------------------- «Лента побед»
@seo_router.api_route("/victories", methods=["GET", "HEAD"], include_in_schema=False)
def victories_index():
    if (r := _guard()) is not None:
        return r
    rows = _rows("SELECT id, title, after_text, created_at FROM victories WHERE is_demo = 0 AND moderation = 'ok' "
                 "ORDER BY created_at DESC, id DESC LIMIT ?", (LIST_MAX,))
    items = "".join(f'<li><h2><a href="/victories/{r["id"]}">{html.escape(r["title"] or "История победы")}</a></h2>'
                    f'<p><time datetime="{_day(r["created_at"])}">{_date_ru(r["created_at"])}</time> — '
                    f'{html.escape(_snippet(r["after_text"], 300))}</p></li>' for r in rows)
    body = (f"<h1>Лента побед — как граждане добиваются ответа от госорганов</h1>{_nav('/victories')}"
            f"<ul class=\"seo-list\">{items or '<li>Историй пока нет.</li>'}</ul>")
    return _page("/victories", "Лента побед по АППК РК — реальные примеры обжалования отписок госорганов и исков в СМАС",
                 "Реальные примеры: как жители Казахстана обжаловали отписки акиматов и госорганов по АППК РК — "
                 "жалобы в eOtinish, административные иски в СМАС. Обезличено, без персональных данных.",
                 body, "feed")


@seo_router.api_route("/victories/{item_id:int}", methods=["GET", "HEAD"], include_in_schema=False)
def victory(item_id: int):
    if (r := _guard()) is not None:
        return r
    rows = _rows("SELECT id, title, tags, before_text, after_text, created_at FROM victories "
                 "WHERE id = ? AND is_demo = 0 AND moderation = 'ok'", (item_id,))
    if not rows:
        raise HTTPException(404, "not found")
    v = rows[0]
    title = v["title"] or "История победы"
    tags = [t for t in (v["tags"] or "").split(",") if t]
    body = (f"<h1>{html.escape(title)}</h1>{_nav('/victories')}"
            f'<p class="muted"><time datetime="{_day(v["created_at"])}">{_date_ru(v["created_at"])}</time>'
            + (" · " + ", ".join(html.escape(t) for t in tags) if tags else "") + "</p>"
            f"<h2>Было</h2>{_paras(v['before_text'])}<h2>Стало</h2>{_paras(v['after_text'])}")
    near = _near("victories", "is_demo = 0", "created_at", "title", v["created_at"], v["id"])
    body += _more([(f"/victories/{r['id']}", r["title"] or "История победы") for r in near]
                  + [("/victories", "Вся лента побед")])
    return _page(f"/victories/{v['id']}", f"{title} · Лента побед · Khalen K",
                 _snippet(f"{v['before_text']} → {v['after_text']}"), body, f"victory-{v['id']}", og_type="article")


# ---------------------------------------------------------------- «SOS: Хвостатые» — closed rescue reports only
_SOS_COLS = "id, region, category, landmark, description, photos_json, report_text, report_photos_json, resolved_at"


def _place(row) -> str:
    return REGIONS.get(row["region"], ("", "Казахстан", ""))[1]


@seo_router.api_route("/sos/reports", methods=["GET", "HEAD"], include_in_schema=False)
def sos_reports():
    if (r := _guard()) is not None:
        return r
    rows = _rows(f"SELECT {_SOS_COLS} FROM sos_alerts WHERE {ARCHIVED} "
                 "ORDER BY resolved_at DESC, id DESC LIMIT ?", (LIST_MAX,))
    items = "".join(f'<li><h2><a href="/sos/report/{r["id"]}">{html.escape(CATEGORIES.get(r["category"], "SOS"))} — '
                    f'{html.escape(_place(r))}</a></h2><p><time datetime="{_day(r["resolved_at"])}">'
                    f'{_date_ru(r["resolved_at"])}</time> — {html.escape(_snippet(r["report_text"], 300))}</p></li>'
                    for r in rows)
    body = (f"<h1>SOS: Хвостатые — истории спасения животных</h1>{_nav('/sos/reports')}"
            "<p>Архив закрытых SOS-сигналов: фотоотчёты волонтёров и приютов «До → После».</p>"
            f"<ul class=\"seo-list\">{items or '<li>Отчётов пока нет.</li>'}</ul>")
    return _page("/sos/reports", "SOS: Хвостатые — фото-отчёты спасения и помощь животным по регионам Казахстана",
                 "SOS: Хвостатые — помощь животным в Казахстане: архив спасений с фото-отчётами волонтёров и "
                 "приютов «До → После» по регионам.",
                 body, "sos/reports")


@seo_router.api_route("/sos/report/{item_id:int}", methods=["GET", "HEAD"], include_in_schema=False)
def sos_report(item_id: int):
    if (r := _guard()) is not None:
        return r
    rows = _rows(f"SELECT {_SOS_COLS} FROM sos_alerts WHERE id = ? AND {ARCHIVED}", (item_id,))
    if not rows:
        raise HTTPException(404, "not found")
    a = rows[0]
    cat, place = CATEGORIES.get(a["category"], "SOS"), _place(a)

    def imgs(js: str, alt: str) -> str:
        return "".join(f'<img src="/api/sos/photos/{html.escape(n)}" alt="{html.escape(alt)}" loading="lazy">'
                       for n in photos.existing(photos.names_of(js)))

    body = (f"<h1>{html.escape(cat)} — {html.escape(place)}: история спасения</h1>{_nav('/sos/reports')}"
            f'<p class="muted">Закрыто <time datetime="{_day(a["resolved_at"])}">{_date_ru(a["resolved_at"])}</time></p>'
            f"<h2>До: SOS-сигнал</h2><p>Ориентир: {html.escape(a['landmark'])}</p>{_paras(a['description'])}"
            f"{imgs(a['photos_json'], 'Фото из SOS-сигнала')}"
            f"<h2>После: фотоотчёт</h2>{_paras(a['report_text'])}{imgs(a['report_photos_json'], 'Фотоотчёт о спасении')}")
    near = _near("sos_alerts", ARCHIVED, "resolved_at", "region, category", a["resolved_at"], a["id"])
    body += _more([(f"/sos/report/{r['id']}", f"{CATEGORIES.get(r['category'], 'SOS')} — {_place(r)}") for r in near]
                  + [("/sos/reports", "Все истории спасения")])
    return _page(f"/sos/report/{a['id']}", f"{cat} — {place}: история спасения · Khalen K",
                 _snippet(f"{cat}, {place}. {a['report_text']}"), body, f"sos/report/{a['id']}", og_type="article")


# ---------------------------------------------------------------- sitemap.xml
@seo_router.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap():
    def url(loc: str, lastmod: str = "", priority: str = "") -> str:
        return ("<url><loc>" + html.escape(SITE + loc) + "</loc>" + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "")
                + (f"<priority>{priority}</priority>" if priority else "") + "</url>")

    arnur = _rows("SELECT id, updated_at, created_at FROM arnur_posts ORDER BY id")
    wins = _rows("SELECT id, created_at FROM victories WHERE is_demo = 0 AND moderation = 'ok' ORDER BY id")
    sos = _rows(f"SELECT id, resolved_at FROM sos_alerts WHERE {ARCHIVED} ORDER BY id")
    newest = lambda xs: max((x for x in xs if x), default="")    # noqa: E731
    parts = [url("/", "", "1.0"),
             url("/arnur", newest(_day(r["updated_at"] or r["created_at"]) for r in arnur), "0.9"),
             url("/victories", newest(_day(r["created_at"]) for r in wins), "0.8"),
             url("/sos/reports", newest(_day(r["resolved_at"]) for r in sos), "0.8")]
    parts += [url(f"/arnur/{r['id']}", _day(r["updated_at"] or r["created_at"]), "0.7") for r in arnur]
    parts += [url(f"/victories/{r['id']}", _day(r["created_at"]), "0.6") for r in wins]
    parts += [url(f"/sos/report/{r['id']}", _day(r["resolved_at"]), "0.6") for r in sos]
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
           + "\n".join(parts) + "\n</urlset>\n")
    return Response(xml, media_type="application/xml; charset=utf-8", headers={"Cache-Control": "public, max-age=3600"})
