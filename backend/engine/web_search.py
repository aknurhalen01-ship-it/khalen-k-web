"""Cascading web search without paid APIs + page extraction (V2.0, «Веб-каскад»).

* Engines, in order (WEB_ENGINES, default «brave,rss,ddg,startpage»): the official Brave Search API (only when
  BRAVE_SEARCH_KEY is set; its terms allow automated queries) -> open RSS feeds of KZ news sites (tengrinews, zakon,
  inform.kz, orda.kz, kursiv.media; no keys, cached 30 min, an unreachable feed 10 min; lemma match against the query) -> DuckDuckGo HTML -> Startpage ->
  Google basic HTML. Google is OPT-IN (add «google» to WEB_ENGINES): its robots.txt disallows /search and its terms
  forbid automated queries. A 429 / 403 / 5xx, a timeout or an anti-bot / captcha page moves to the next engine —
  a captcha / anti-bot answer (incl. DDG's 202) is never solved or bypassed (no proxies, no UA rotation); the engine
  is rested for ENGINE_REST seconds instead.
* Zero-PII: the query passes pii.scrub_pii before it leaves the server (placeholders like «[ИИН]» are dropped from the
  query); no cookies are kept between requests; the User-Agent names the service honestly (WEB_USER_AGENT).
* Single-Flight: concurrent identical searches / page fetches await one asyncio.Future.
* Cache: data/search_cache.db (SQLite WAL), bodies compressed with zstandard; TTL 6 h for news / politics / prices,
  7 days for everything else. Only public search results and page text are cached — never a user's message.
* Pages: httpx.stream with a hard 200 KB cap (the rest is never read), text/html only, redirects followed by hand
  (≤ 3) with an SSRF guard on every hop (only public IPs, http/https, standard ports). selectolax (Lexbor) parses;
  scripts, styles, navigation, forms, iframes and ad blocks are removed before the text is taken; site profiles for
  adilet.zan.kz, tengrinews.kz, zakon.kz, informburo.kz, else a universal main-content extractor (text density).
* Pseudo-Relevance Feedback: prf_terms() takes the key lemmas of the first snippets; research() re-asks with them when
  the first round is thin (or deep=True for the essay / manifesto co-author).
Nothing is logged except engine names, HTTP status codes and counts."""
import asyncio
import hashlib
import ipaddress
import json
import os
import re
import socket
import sqlite3
import threading
import time
from urllib.parse import parse_qs, quote_plus, urljoin, urlsplit

import httpx

from engine.text import lemmas, scrub

ENGINES = [e.strip() for e in os.environ.get("WEB_ENGINES", "brave,rss,wiki,ddg,startpage").split(",") if e.strip()]
# V3.0 OFFLINE_KNOWLEDGE=1: the only network left in a dialogue is the four open KZ news feeds (and their own pages)
OFFLINE = os.environ.get("OFFLINE_KNOWLEDGE", "1").strip() not in ("0", "false", "no")
if OFFLINE:
    ENGINES = [e for e in ENGINES if e == "rss"] or ["rss"]
BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"
BRAVE_KEY = os.environ.get("BRAVE_SEARCH_KEY", "").strip()       # never logged; empty = the API step is skipped
# open RSS feeds (no keys, no captchas): «name=url» pairs, comma-separated, override with RSS_FEEDS in .env
FEEDS = dict(x.split("=", 1) for x in os.environ.get("RSS_FEEDS", "").split(",") if "=" in x) or {
    "tengrinews.kz": "https://tengrinews.kz/news.rss",
    "inform.kz": "https://www.inform.kz/rss/ru.xml",
    "orda.kz": "https://orda.kz/feed/",
    "kursiv.media": "https://kursiv.media/feed/",
}
FEED_TTL = 30 * 60
USER_AGENT = os.environ.get("WEB_USER_AGENT", "Mozilla/5.0 (compatible; KhalenK-Search/2.0; +https://khalen-k.com)")
CACHE_DB = os.environ.get("SEARCH_CACHE_DB") or os.path.join(
    os.path.dirname(os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db")), "search_cache.db")
TIMEOUT = 8.0
PAGE_CAP = 200 * 1024
ENGINE_REST = 600.0                           # s an engine rests after a 429 / captcha
TTL_FRESH, TTL_DEFAULT = 6 * 3600, 7 * 86400
_FRESH_RX = re.compile(r"новост|сегодня|вчера|сейчас|последн|свеж|выбор|президент|парламент|мажилис|сенат|правительств|"
                       r"министр|акимат|курс\w* (доллар|валют|тенге)|цен[аы]|санкци|войн|конфликт|протест|погод|жаңалық|"
                       r"бүгін|сайлау|\b20\d\d\b", re.I)
_CAPTCHA_RX = re.compile(r"captcha|unusual traffic|anomaly-modal|bots use duckduckgo|are you a robot|/sorry/index|"
                         r"проверка, что вы не робот|подтвердите, что вы не робот|cf-challenge|challenge-platform", re.I)
_transport = None                             # tests plug an httpx.MockTransport in here
_rest_until: dict = {}
_flight: dict = {}
_db_lock = threading.Lock()
_db_ready = False


# ---------------------------------------------------------------- cache (SQLite WAL + zstandard)
def _zc():
    import zstandard
    return zstandard.ZstdCompressor(level=6), zstandard.ZstdDecompressor()


def _conn():
    global _db_ready
    c = sqlite3.connect(CACHE_DB, timeout=5)
    if not _db_ready:
        with _db_lock:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, kind TEXT NOT NULL, body BLOB NOT NULL, "
                      "expires INTEGER NOT NULL)")
            c.execute("CREATE INDEX IF NOT EXISTS cache_exp ON cache(expires)")
            _db_ready = True
    return c


def cache_get(key: str):
    try:
        c = _conn()
        try:
            r = c.execute("SELECT body, expires FROM cache WHERE key = ?", (key,)).fetchone()
        finally:
            c.close()
    except sqlite3.Error:
        return None
    if not r or r[1] < time.time():
        return None
    return json.loads(_zc()[1].decompress(r[0]))


def cache_put(key: str, kind: str, value, ttl: int) -> None:
    body = _zc()[0].compress(json.dumps(value, ensure_ascii=False).encode())
    try:
        c = _conn()
        try:
            with c:
                c.execute("INSERT OR REPLACE INTO cache VALUES (?, ?, ?, ?)", (key, kind, body, int(time.time() + ttl)))
                c.execute("DELETE FROM cache WHERE expires < ?", (int(time.time()),))
        finally:
            c.close()
    except sqlite3.Error:
        pass


def ttl_for(query: str) -> int:
    return TTL_FRESH if _FRESH_RX.search(query or "") else TTL_DEFAULT


def _key(*parts) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()


async def _single_flight(key: str, factory):
    fut = _flight.get(key)
    if fut is not None:
        return await asyncio.shield(fut)
    fut = asyncio.get_running_loop().create_future()
    _flight[key] = fut
    try:
        val = await factory()
        fut.set_result(val)
        return val
    except BaseException as e:
        fut.set_exception(e)
        fut.exception()
        raise
    finally:
        _flight.pop(key, None)


# ---------------------------------------------------------------- HTTP
def _client() -> httpx.AsyncClient:
    kw = {"timeout": httpx.Timeout(TIMEOUT, connect=5.0), "follow_redirects": False,
          "headers": {"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml",
                      "Accept-Language": "ru-RU,ru;q=0.9,kk;q=0.8,en;q=0.5"}}
    if _transport is not None:
        kw["transport"] = _transport
    return httpx.AsyncClient(**kw)


def _public_host(host: str) -> bool:
    """SSRF guard: every address the host resolves to must be a public unicast address."""
    if _transport is not None:                    # tests: the mock transport never touches the network
        return bool(host)
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            return False
    return bool(infos)


async def _safe_url(url: str) -> bool:
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.port not in (None, 80, 443):
        return False
    return await asyncio.to_thread(_public_host, u.hostname)


async def _get_capped(client: httpx.AsyncClient, url: str, cap: int = PAGE_CAP):
    """(status, final_url, html) with at most `cap` bytes read; redirects by hand with the SSRF guard on each hop."""
    for _ in range(4):
        if not await _safe_url(url):
            return 0, url, ""
        async with client.stream("GET", url) as r:
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            ctype = r.headers.get("content-type", "")
            if r.status_code != 200 or ("html" not in ctype and "xml" not in ctype and ctype):
                return r.status_code, url, ""
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) >= cap:
                    break                               # the rest of the page is never downloaded
            enc = r.charset_encoding or "utf-8"
            return 200, url, bytes(buf[:cap]).decode(enc, errors="replace")
    return 0, url, ""


# ---------------------------------------------------------------- result parsers
def _tree(html: str):
    from selectolax.lexbor import LexborHTMLParser
    return LexborHTMLParser(html)


def _clean_ws(s: str) -> str:
    return " ".join((s or "").split())


def _ddg_url(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    u = urlsplit(href)
    if u.hostname and u.hostname.endswith("duckduckgo.com") and u.path.startswith("/l/"):
        return parse_qs(u.query).get("uddg", [""])[0]
    return href


def parse_ddg(html: str) -> list[dict]:
    out = []
    for r in _tree(html).css("div.result"):
        if "result--ad" in (r.attributes.get("class") or ""):
            continue
        a = r.css_first("a.result__a")
        if not a:
            continue
        sn = r.css_first(".result__snippet")
        out.append({"title": _clean_ws(a.text()), "url": _ddg_url(a.attributes.get("href") or ""),
                    "snippet": _clean_ws(sn.text() if sn else "")})
    return out


def parse_startpage(html: str) -> list[dict]:
    out = []
    for r in _tree(html).css("div.result, div.w-gl__result"):
        a = r.css_first("a.result-title, a.w-gl__result-title, a.result-link")
        if not a:
            continue
        h = a.css_first("h2, h3")
        sn = r.css_first("p.description, p.w-gl__description, .description")
        out.append({"title": _clean_ws((h or a).text()), "url": a.attributes.get("href") or "",
                    "snippet": _clean_ws(sn.text() if sn else "")})
    return out


def parse_google(html: str) -> list[dict]:
    out, seen = [], set()
    for a in _tree(html).css("a"):
        href = a.attributes.get("href") or ""
        h3 = a.css_first("h3")
        if not h3:
            continue
        if href.startswith("/url?"):
            href = parse_qs(urlsplit(href).query).get("q", [""])[0]
        if not href.startswith("http") or "google." in (urlsplit(href).hostname or "") or href in seen:
            continue
        seen.add(href)
        box = a.parent.parent if a.parent and a.parent.parent else a
        snippet = _clean_ws(box.text()).replace(_clean_ws(h3.text()), "", 1)
        out.append({"title": _clean_ws(h3.text()), "url": href, "snippet": snippet[:400]})
    return out


SEARCH = {
    "ddg": (lambda q, lang: f"https://html.duckduckgo.com/html/?q={quote_plus(q)}&kl={'kz-ru' if lang != 'en' else 'us-en'}",
            parse_ddg),
    "startpage": (lambda q, lang: f"https://www.startpage.com/sp/search?query={quote_plus(q)}&language="
                                  f"{'russian' if lang != 'en' else 'english'}", parse_startpage),
    "google": (lambda q, lang: f"https://www.google.com/search?q={quote_plus(q)}&hl={'ru' if lang != 'en' else 'en'}&gbv=1&num=10",
               parse_google),
}


def clean_query(query: str) -> str:
    """Zero-PII: the shredder first, its placeholders («[ИИН]», «[телефон]» …) never go out."""
    q = scrub(query or "")[0]
    q = re.sub(r"\[[^\]]{1,40}\]", " ", q)
    return _clean_ws(q)[:200]


def _valid(r: dict) -> bool:
    u = urlsplit(r.get("url") or "")
    return u.scheme in ("http", "https") and bool(u.hostname) and bool(r.get("title"))


# ---------------------------------------------------------------- Brave Search API (official; automated use allowed)
def _strip_tags(s: str) -> str:
    return _clean_ws(re.sub(r"<[^>]{0,200}>", " ", s or "").replace("&quot;", '"').replace("&amp;", "&")
                     .replace("&#x27;", "'").replace("&lt;", "<").replace("&gt;", ">"))


async def _get_json(client: httpx.AsyncClient, url: str, headers: dict, cap: int = 512 * 1024):
    async with client.stream("GET", url, headers=headers) as r:
        if r.status_code != 200:
            return r.status_code, None
        buf = bytearray()
        async for chunk in r.aiter_bytes():
            buf += chunk
            if len(buf) > cap:
                return 0, None
        try:
            return 200, json.loads(bytes(buf))
        except ValueError:
            return 0, None


async def _brave(client, q: str, lang: str, k: int):
    """(status, results). 401/403 (bad key) rests the API for a day, 429 (rate / quota) for ENGINE_REST."""
    if not BRAVE_KEY:
        return "nokey", []
    params = f"?q={quote_plus(q)}&count={min(max(k, 1), 20)}&safesearch=moderate&text_decorations=false"
    if lang == "ru":
        params += "&search_lang=ru"
    status, data = await _get_json(client, BRAVE_URL + params,
                                   {"Accept": "application/json", "X-Subscription-Token": BRAVE_KEY})
    if status != 200 or not isinstance(data, dict):
        if status in (401, 403):
            _rest_until["brave"] = time.monotonic() + 86400
        elif status == 429:
            _rest_until["brave"] = time.monotonic() + ENGINE_REST
        return status, []
    out = []
    for r in ((data.get("web") or {}).get("results") or [])[:k]:
        if isinstance(r, dict):
            out.append({"title": _strip_tags(r.get("title", "")), "url": r.get("url") or "",
                        "snippet": _strip_tags(r.get("description", ""))})
    return 200, out


# ---------------------------------------------------------------- open RSS feeds (cached 30 min)
def parse_feed(xml, site: str) -> list[dict]:
    """RSS 2.0 / Atom items -> [{title, url, snippet, date}]. A pull parser: a feed cut at the size cap still yields
    every complete item before the cut. ElementTree never resolves external entities."""
    import xml.etree.ElementTree as ET
    data = xml.encode("utf-8", errors="replace") if isinstance(xml, str) else xml
    pp = ET.XMLPullParser(events=("end",))
    out = []

    def take(it):
        f = {c.tag.rsplit("}", 1)[-1]: c for c in it}
        link = f.get("link")
        url = (link.text or link.get("href") or "").strip() if link is not None else ""
        title = _strip_tags((f["title"].text or "") if "title" in f else "")
        desc = next((_strip_tags(f[x].text or "") for x in ("description", "summary", "content") if x in f and f[x].text), "")
        date = next(((f[x].text or "").strip() for x in ("pubDate", "updated", "published") if x in f), "")
        if url.startswith("http") and title:
            out.append({"title": title, "url": url, "snippet": desc[:400], "date": date, "site": site})

    try:
        for i in range(0, len(data), 16384):
            pp.feed(data[i:i + 16384])
            for _ev, el in pp.read_events():
                if el.tag.rsplit("}", 1)[-1] in ("item", "entry"):
                    take(el)
                    el.clear()
                    if len(out) >= 80:
                        return out
    except ET.ParseError:
        pass                                    # truncated / broken tail: keep the items parsed so far
    return out


async def _feed(client, site: str, url: str) -> list[dict]:
    key = _key("feed", url)
    hit = await asyncio.to_thread(cache_get, key)
    if hit is not None:
        return hit

    async def run():
        buf, target = bytearray(), url
        try:
            for _hop in range(4):                    # redirects by hand, the SSRF guard on every hop
                if not await _safe_url(target):
                    return []
                async with client.stream("GET", target, headers={"Accept": "application/rss+xml, application/xml, text/xml"}) as r:
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                        target = urljoin(target, r.headers["location"])
                        continue
                    if r.status_code != 200:
                        print("web_search: feed", site, r.status_code, flush=True)
                        await asyncio.to_thread(cache_put, key, "feed", [], 600)
                        return []
                    async for chunk in r.aiter_bytes():
                        buf += chunk
                        if len(buf) >= 600 * 1024:
                            break
                    break
        except (httpx.HTTPError, OSError) as e:
            print("web_search: feed", site, type(e).__name__, flush=True)
            return []
        items = await asyncio.to_thread(parse_feed, bytes(buf), site)
        await asyncio.to_thread(cache_put, key, "feed", items, FEED_TTL if items else 600)   # an empty feed: 10 min
        return items

    return await _single_flight(key, run)


_GENERAL_NEWS = re.compile(r"(?<!\w)(что нового|что слышно|что пишут|новост\w*|последние (события|известия)|жаңалық\w*)", re.I)
_GENERIC_NEWS = {"новый", "новость", "казахстан", "сегодня", "последний", "событие", "слышно", "писать", "известие", "мир",
                 "страна", "свежий", "жаңалық", "қазақстан", "бүгін"}


def rss_match(q: str, items: list[dict], k: int) -> list[dict]:
    """Items that share the query's content lemmas: ≥ 2 of them, or all of them for a 1–2 word query."""
    ql = {x for x in lemmas(q) if len(x) > 2} - _GENERIC_NEWS
    if not ql:
        return items[:k] if _GENERAL_NEWS.search(q or "") else []      # «что нового?» -> the latest items of every feed
    need = min(2, len(ql))
    scored = []
    for n, it in enumerate(items):
        tl = set(lemmas(f"{it['title']} {it['snippet']}"))
        hit = len(ql & tl)
        if hit >= need:
            scored.append((-(hit + (0.5 if ql & set(lemmas(it["title"])) else 0)), n, it))
    return [it for *_r, it in sorted(scored)[:k]]


async def _rss(client, q: str, k: int):
    lists = await asyncio.gather(*(_feed(client, site, url) for site, url in FEEDS.items()), return_exceptions=True)
    items = [it for lst in lists if isinstance(lst, list) for it in lst]
    if not items:
        return "nofeeds", []
    # interleave the feeds (newest first in each) so a general digest is not one outlet only
    by_site = [lst for lst in lists if isinstance(lst, list) and lst]
    mixed = [lst[i] for i in range(max(map(len, by_site))) for lst in by_site if i < len(lst)]
    return 200, await asyncio.to_thread(rss_match, q, mixed, k)


async def _wiki(client, q: str, lang: str, k: int):
    """The official MediaWiki search API (no key, no captcha): title + snippet + article link."""
    from urllib.parse import quote, urlencode
    host = ("kk" if lang in ("kz", "kk") else "ru") + ".wikipedia.org"
    url = f"https://{host}/w/api.php?" + urlencode({"action": "query", "list": "search", "srsearch": q, "srlimit": min(k, 5),
                                                    "srprop": "snippet", "format": "json", "formatversion": "2"})
    status, data = await _get_json(client, url, {"Accept": "application/json"})
    if status != 200 or not isinstance(data, dict):
        return status, []
    return 200, [{"title": r.get("title", ""), "url": f"https://{host}/wiki/{quote(r.get('title', '').replace(' ', '_'))}",
                  "snippet": _strip_tags(r.get("snippet", ""))} for r in (data.get("query") or {}).get("search") or []]


async def _search_engines(q: str, lang: str, k: int) -> dict:
    tried = []
    async with _client() as client:
        for name in ENGINES:
            if _rest_until.get(name, 0) > time.monotonic():
                continue
            if name in ("brave", "rss", "wiki"):
                try:
                    status, results = await (_brave(client, q, lang, k) if name == "brave" else
                                             _rss(client, q, k) if name == "rss" else _wiki(client, q, lang, k))
                except (httpx.HTTPError, OSError) as e:
                    tried.append(f"{name}:{type(e).__name__}")
                    continue
                results = [r for r in results if _valid(r)]
                if not results:
                    tried.append(f"{name}:{status if status != 200 else 'empty'}")
                    continue
                print("web_search:", name, "ok", len(results), "after", tried or "-", flush=True)
                return {"engine": name, "results": results[:k], "tried": tried}
            if name not in SEARCH:
                continue
            url_of, parse = SEARCH[name]
            try:
                status, _final, html = await _get_capped(client, url_of(q, lang), cap=400 * 1024)
            except (httpx.HTTPError, OSError) as e:
                tried.append(f"{name}:{type(e).__name__}")
                continue
            if status != 200 or _CAPTCHA_RX.search(html[:60000]):
                why = status if status != 200 else "captcha"
                tried.append(f"{name}:{why}")
                if why in (202, 429, 403, "captcha"):   # 202 = DuckDuckGo's anti-bot interstitial
                    _rest_until[name] = time.monotonic() + ENGINE_REST
                continue
            results = [r for r in parse(html) if _valid(r)]
            if not results:
                tried.append(f"{name}:empty")
                continue
            dedup, seen = [], set()
            for r in results:
                key = r["url"].split("#")[0].rstrip("/")
                if key not in seen:
                    seen.add(key)
                    dedup.append(r)
            print("web_search:", name, "ok", len(dedup), "after", tried or "-", flush=True)
            return {"engine": name, "results": dedup[:k], "tried": tried}
    print("web_search: no engine answered", tried, flush=True)
    return {"engine": None, "results": [], "tried": tried}


async def search(query: str, lang: str = "ru", k: int = 6) -> dict:
    """{"query" (the anonymised one), "engine", "results": [{title, url, snippet}], "cached"}."""
    q = clean_query(query)
    if len(q) < 2:
        return {"query": q, "engine": None, "results": [], "cached": False}
    key = _key("search", q.lower(), lang, k)
    hit = await asyncio.to_thread(cache_get, key)
    if hit is not None:
        return {**hit, "cached": True}

    async def run():
        res = await _search_engines(q, lang, k)
        out = {"query": q, "engine": res["engine"], "results": res["results"]}
        if res["results"]:
            await asyncio.to_thread(cache_put, key, "search", out, ttl_for(q))
        return out

    return {**await _single_flight(key, run), "cached": False}


# ---------------------------------------------------------------- page extraction
_DROP = ("script", "style", "noscript", "iframe", "form", "nav", "footer", "header", "aside", "svg", "button", "select",
         "template", "object", "embed")
_AD_RX = re.compile(r"(^|[\s_-])(ad|ads|adv|advert|banner|promo|sponsor|social|share|related|comment|subscribe|cookie|"
                    r"popup|modal|newsletter|breadcrumbs?|menu|sidebar|footer|header|rek|reklama)([\s_-]|$)", re.I)
PROFILES = {
    "adilet.zan.kz": ["div.container_gamma.text", "div.text", "article", "#doc"],
    "tengrinews.kz": ["div.content_main_text", "div.tn-news-text", "article"],
    "zakon.kz": ["div.content", "div.full-text", "article", "div.newscontent"],
    "informburo.kz": ["div.article-text", "div.article__body", "article"],
}


def _strip(tree) -> None:
    """Scripts, styles, navigation, forms … and ad / share / comment blocks out — outermost nodes only, so a subtree is
    never decomposed twice."""
    tree.strip_tags(list(_DROP), recursive=True)
    doomed = [n for n in tree.css("[class], [id]")
              if n.tag not in ("body", "html", "main", "article")
              and _AD_RX.search(f"{n.attributes.get('class') or ''} {n.attributes.get('id') or ''}")]
    ids = {n.mem_id for n in doomed}
    for n in doomed:
        p, inside = n.parent, False
        while p is not None:
            if p.mem_id in ids:
                inside = True
                break
            p = p.parent
        if not inside:
            n.decompose()


def _block_text(node) -> str:
    parts = []
    for p in node.css("p, li, h2, h3, h4, blockquote, td"):
        t = _clean_ws(p.text(separator=" "))
        # a sentence; or a short list line with a quantity («Яйцо — 1 шт», «Мука — 3 ст. л.»)
        if len(t) >= 25 or (p.tag == "li" and len(t) >= 4 and any(ch.isdigit() for ch in t) or (p.tag == "li" and re.search(r"по вкусу|щепотк", t))):
            parts.append(t)
    return "\n".join(dict.fromkeys(parts)) if parts else _clean_ws(node.text(separator=" "))


def extract(html: str, url: str = "") -> dict:
    """{"title", "text", "site"}: the main content only."""
    tree = _tree(html)
    t = tree.css_first("title")
    title = _clean_ws(t.text()) if t else ""
    og = tree.css_first('meta[property="og:title"]')
    if og and og.attributes.get("content"):
        title = _clean_ws(og.attributes["content"])
    _strip(tree)
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    text = ""
    for dom, sels in PROFILES.items():
        if host == dom or host.endswith("." + dom):
            for s in sels:
                n = tree.css_first(s)
                if n:
                    text = _block_text(n)
                    if len(text) > 200:
                        break
    if len(text) < 200:                         # universal: the parent with the most direct paragraph text
        score: dict = {}
        nodes: dict = {}
        for para in tree.css("p"):
            par = para.parent
            if par is None:
                continue
            n = len(para.text().strip())
            if n > 40:
                score[par.mem_id] = score.get(par.mem_id, 0) + n
                nodes[par.mem_id] = par
        if score:
            text = _block_text(nodes[max(score, key=score.get)])
        else:
            text = _clean_ws((tree.body or tree.root).text(separator=" "))
    return {"title": title, "text": text[:20000], "site": host}


def _feed_host(url: str) -> bool:
    host = (httpx.URL(url).host or "").removeprefix("www.")
    return any(host == urlsplit(f).hostname.removeprefix("www.") for f in FEEDS.values())


async def fetch_page(url: str) -> dict | None:
    if OFFLINE and not _feed_host(url):
        return None                               # offline: only the news outlets' own pages may be read
    key = _key("page", url)
    hit = await asyncio.to_thread(cache_get, key)
    if hit is not None:
        return hit

    async def run():
        try:
            async with _client() as client:
                status, final, html = await _get_capped(client, url)
        except (httpx.HTTPError, OSError):
            return None
        if status != 200 or not html or _CAPTCHA_RX.search(html[:30000]):
            return None
        page = await asyncio.to_thread(extract, html, final)
        page["url"] = final
        if len(page["text"]) >= 200:
            await asyncio.to_thread(cache_put, key, "page", page, ttl_for(page["title"]))
            return page
        return None

    return await _single_flight(key, run)


# ---------------------------------------------------------------- Pseudo-Relevance Feedback + research
def prf_terms(query: str, results: list[dict], n: int = 3) -> list[str]:
    """The lemmas most frequent in the first snippets that are not in the query (and not stop words)."""
    ql = set(lemmas(query))
    freq: dict = {}
    for r in results[:5]:
        for lm in set(lemmas(f"{r.get('title', '')} {r.get('snippet', '')}")):
            if lm not in ql and len(lm) > 3 and not lm.isdigit():
                freq[lm] = freq.get(lm, 0) + 1
    return [t for t, c in sorted(freq.items(), key=lambda x: (-x[1], x[0])) if c >= 2][:n]


async def research(query: str, lang: str = "ru", pages: int = 3, deep: bool = False) -> dict:
    """search -> (PRF re-query if thin or deep) -> fetch the top pages concurrently (≤ 3 at a time)."""
    first = await search(query, lang)
    results = list(first["results"])
    terms = prf_terms(first["query"], results) if results else []
    if terms and (deep or len(results) < 4):
        more = await search(first["query"] + " " + " ".join(terms), lang)
        seen = {r["url"] for r in results}
        results += [r for r in more["results"] if r["url"] not in seen]
    sem = asyncio.Semaphore(3)

    async def one(r):
        async with sem:
            return await fetch_page(r["url"])

    want = results[:max(pages + 2, pages)]
    fetched = await asyncio.gather(*(one(r) for r in want), return_exceptions=True)
    docs = []
    for r, p in zip(want, fetched):
        if isinstance(p, dict) and p.get("text"):
            docs.append({**p, "snippet": r.get("snippet", ""), "title": p.get("title") or r.get("title", "")})
        if len(docs) >= pages:
            break
    return {"query": first["query"], "engine": first.get("engine"), "results": results, "prf": terms, "docs": docs,
            "cached": first.get("cached", False)}
