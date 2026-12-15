"""V3.0: OFFLINE_KNOWLEDGE=1 (the default) — every encyclopedic / dictionary / persona answer comes from the local
golden_library.db on NVMe (FTS5 + bm25, zstd bodies, mmap), 1–5 ms, no network; the MediaWiki functions below are used
only with OFFLINE_KNOWLEDGE=0 (and by build_library.py at build time).

Open knowledge without keys or captchas: the official MediaWiki APIs (Wikipedia, Wiktionary; RU + KK) and the local
«Золотая библиотека» (data/golden_library.db, SQLite FTS5 + bm25, read-only, mmap — on disk, not in RAM).

* MediaWiki: action=query (list=search / prop=extracts&explaintext=1), one honest User-Agent with the site URL (the
  Wikimedia User-Agent policy), results cached in search_cache.db (zstd, TTL 7 days) through web_search's cache and
  Single-Flight; the query is PII-scrubbed (web_search.clean_query) and stripped of question words before it goes out.
* Wikipedia text is CC BY-SA: every answer built from it carries the article link and the licence in its source card.
* Wiktionary: the meanings («Значение»), synonyms, antonyms and etymology of one word, parsed from the plain extract.
* golden_library.db: built by backend/build_library.py — the author's public posts and manifestos (arnur_posts), the
  platform's own documentation, a base dictionary and encyclopedic intros fetched from the same APIs at build time."""
import asyncio
import json
import os
import re
import sqlite3
from urllib.parse import quote, urlencode

from engine import web_search as ws
from engine.text import norm_text, stem

TTL = 7 * 86400
OFFLINE = os.environ.get("OFFLINE_KNOWLEDGE", "1").strip() not in ("0", "false", "no")
LIB_DB = os.environ.get("GOLDEN_LIBRARY_DB") or os.path.join(
    os.path.dirname(os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db")), "golden_library.db")
WIKI_LICENSE = "CC BY-SA 4.0"
_Q_WORDS = re.compile(r"(?<!\w)(что|кто|как|какой|какая|какое|какие|где|когда|почему|зачем|сколько|ли|такое|такой|такая|"
                      r"это|значит|означает|значение|смысл|слова?|термина?|понятия?|устроен\w*|работает|расскажи\w*|объясни\w*|"
                      r"подскажи\w*|пожалуйста|мне|про|о|об|в|на|и|а|не|деген|не|қалай|кім|бұл|сөзі|сөздің|мағынасы|"
                      r"да|ладно|неужели|разве|ну|вообще|же|ведь|вот|просто|правда|конечно|может|можно|ли|тогда|"
                      r"коротко|устал\w*|вау|круто|ага)(?!\w)", re.I)


def _wl(lang: str) -> str:
    return "kk" if lang in ("kz", "kk") else "ru"


def topic_words(query: str) -> str:
    """«Как устроен электромотор?» -> «электромотор»: the content words only (what the encyclopedia should look up)."""
    q = ws.clean_query(query)
    q = re.sub(r"[«»\"'?!.,:;()]", " ", q)
    q = _Q_WORDS.sub(" ", q)
    return " ".join(q.split())[:120]


async def _api(host: str, params: dict):
    params = {**params, "format": "json", "formatversion": "2", "utf8": "1"}
    url = f"https://{host}/w/api.php?" + urlencode(params)
    key = ws._key("mw", url)
    hit = await asyncio.to_thread(ws.cache_get, key)
    if hit is not None:
        return hit

    async def run():
        async with ws._client() as client:
            if not await ws._safe_url(url):
                return None
            status, data = await ws._get_json(client, url, {"Accept": "application/json"}, cap=1024 * 1024)
        if status != 200 or not isinstance(data, dict):
            print("knowledge: mediawiki", host, status, flush=True)
            return None
        await asyncio.to_thread(ws.cache_put, key, "mw", data, TTL)
        return data

    return await ws._single_flight(key, run)


def _sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Plain extract -> (intro, [(heading, body)]) without reference / see-also sections."""
    parts = re.split(r"\n(={2,4})\s*(.+?)\s*\1\n", "\n" + (text or ""))
    intro = parts[0].strip()
    out = []
    for i in range(1, len(parts) - 2, 3):
        head, body = parts[i + 1].strip(), parts[i + 2].strip()
        if re.match(r"(Примечания|Литература|Ссылки|См\. также|Источники|Сноскалар|Сілтемелер|Дереккөздер)", head):
            continue
        if body:
            out.append((head, body))
    return intro, out


_AMBIG = re.compile(r"может (означать|относиться|иметь)|многозначн|значения:|мағыналары:|may refer to", re.I)


async def wikipedia(query: str, lang: str = "ru", n: int = 2) -> list[dict]:
    """[{title, url, site, text, sections, license}] — the best n articles (title overlap with the topic first)."""
    if OFFLINE:
        return await asyncio.to_thread(encyclopedia, query, lang, n)
    wl = _wl(lang)
    topic = topic_words(query)
    if len(topic) < 2:
        return []
    host = f"{wl}.wikipedia.org"
    tstems = {stem(w) for w in norm_text(topic).split()}

    async def extract(title):
        ex = await _api(host, {"action": "query", "prop": "extracts", "explaintext": 1, "exsectionformat": "wiki",
                               "redirects": 1, "titles": title})
        pages = ((ex or {}).get("query") or {}).get("pages") or []
        return (pages[0].get("title") or title, pages[0].get("extract") or "") if pages and not pages[0].get("missing") else (title, "")

    # 1) the topic itself as a title (redirects followed: «Электромотор» -> «Электрический двигатель»)
    direct = await extract(topic[:1].upper() + topic[1:]) if len(topic.split()) <= 4 else (topic, "")
    picked = [direct] if len(direct[1]) >= 200 and not _AMBIG.search(direct[1][:400]) else []
    # 2) the search API; a qualifier in brackets the question does not ask about («(завод)») goes last
    data = await _api(host, {"action": "query", "list": "search", "srsearch": topic, "srlimit": 5, "srprop": "snippet"})
    found = ((data or {}).get("query") or {}).get("search") or []

    def score(i_r):
        i, r = i_r
        t = r.get("title", "")
        title = {stem(w) for w in norm_text(re.sub(r"\(.*?\)", "", t)).split()}
        qual = {stem(w) for w in norm_text(" ".join(re.findall(r"\((.*?)\)", t))).split()}
        return (bool(qual - tstems), -len(tstems & title), i)

    for _, r in sorted(enumerate(found), key=score):
        if len(picked) >= n:
            break
        if any(r.get("title", "").lower() == p[0].lower() for p in picked):
            continue
        if picked and score((0, r))[0]:            # «Электромотор (завод)» is noise once the motor itself is found
            break
        picked.append(await extract(r.get("title", "")))
    out = []
    for title, text in picked:
        if len(text) < 80 or _AMBIG.search(text[:400]):
            continue
        intro, secs = _sections(text[:60000])
        body = intro + "\n" + "\n".join(f"{h}\n{b}" for h, b in secs[:6])
        out.append({"title": title, "url": f"https://{host}/wiki/{quote(title.replace(' ', '_'))}", "site": host,
                    "text": body[:20000], "intro": intro[:4000], "sections": [h for h, _ in secs[:8]],
                    "parts": [[h, b[:6000]] for h, b in secs[:12]],
                    "license": WIKI_LICENSE})
    return out


_WORD_RX = re.compile(r"(?:слов[оа]|термин[а]?|понятие|понятия|сөз[і]?)\s*[«\"]?([A-Za-zА-Яа-яЁёӘәІіҢңҒғҮүҰұҚқӨөҺһ-]{2,40})", re.I)
_MEAN_RX = re.compile(r"(?:что (?:значит|означает)|значение|толкование|смысл|синоним\w*|этимологи\w*|мағынасы)\s+(?:слова\s+)?"
                      r"[«\"]?([A-Za-zА-Яа-яЁёӘәІіҢңҒғҮүҰұҚқӨөҺһ-]{2,40})", re.I)


def dictionary_word(query: str) -> str | None:
    """The word a dictionary question asks about: «что значит слово презумпция», «значение слова …», «синоним к …»."""
    m = _WORD_RX.search(query or "") or _MEAN_RX.search(query or "")
    if not m:
        return None
    w = m.group(1).strip("-").lower()
    return None if w in ("слово", "слова", "термин", "понятие") else w


def parse_wiktionary(text: str) -> dict:
    """Plain ru.wiktionary extract -> {meanings, synonyms, antonyms, etymology} (the first language section)."""
    first = re.split(r"\n= [^=]", "\n" + (text or ""))
    body = first[1] if len(first) > 1 else text or ""

    def section(name):
        m = re.search(r"={3,4}\s*" + name + r"\s*={3,4}\n(.*?)(?=\n={2,4}[^=]|\Z)", body, re.S)
        if not m:
            return []
        lines = [ln.strip() for ln in m.group(1).splitlines() if ln.strip() and ln.strip() not in ("—", "?")]
        return list(dict.fromkeys(lines))

    meanings = [re.split(r"\s*◆", ln)[0].strip() for ln in section("Значение")]
    examples = [ln.split("◆", 1)[1].strip() for ln in section("Значение") if "◆" in ln]
    ety = " ".join(section("Этимология"))
    return {"meanings": [m for m in meanings if len(m) > 3][:6], "examples": examples[:2],
            "synonyms": section("Синонимы")[:4], "antonyms": section("Антонимы")[:3], "etymology": ety[:600]}


async def wiktionary(word: str, lang: str = "ru") -> dict | None:
    if OFFLINE:
        return await asyncio.to_thread(dictionary, word, lang)
    wl = _wl(lang)
    w = ws.clean_query(word).lower()
    if not w:
        return None
    for host in ([f"{wl}.wiktionary.org", "ru.wiktionary.org"] if wl != "ru" else ["ru.wiktionary.org"]):
        ex = await _api(host, {"action": "query", "prop": "extracts", "explaintext": 1, "exsectionformat": "wiki",
                               "redirects": 1, "titles": w})
        pages = ((ex or {}).get("query") or {}).get("pages") or []
        text = (pages[0].get("extract") if pages else "") or ""
        d = parse_wiktionary(text) if text else None
        if d and d["meanings"]:
            return {**d, "word": w, "url": f"https://{host}/wiki/{quote(w)}", "site": host, "license": WIKI_LICENSE}
    return None


# ---------------------------------------------------------------- the local golden library (FTS5, read-only, mmap)
_dz = None


def _unz(blob: bytes) -> str:
    global _dz
    if _dz is None:
        import zstandard
        _dz = zstandard.ZstdDecompressor()
    return _dz.decompress(blob).decode()


def _db():
    if not os.path.exists(LIB_DB):
        return None
    con = sqlite3.connect(f"file:{LIB_DB}?mode=ro", uri=True)
    con.execute("PRAGMA mmap_size = 67108864")        # ≤ 64 MB mapped: pages come from the OS page cache, RSS stays bounded
    con.execute("PRAGMA query_only = 1")
    return con


def available() -> bool:
    return os.path.exists(LIB_DB)


def _fts_terms(text: str, cap: int = 8) -> list[str]:
    from engine.text import tokens
    return [t for t in dict.fromkeys(tokens(text)) if len(t) > 1 and t.isalnum()][:cap]


def _match(terms: list[str], op: str = "AND", col: str | None = None) -> str:
    pre = f"{col}:" if col else ""
    return f" {op} ".join(f'{pre}"{t}"*' for t in terms)


def _normal(words: str) -> list[str]:
    """«электромотора» -> «электромотор»: the phrase, its ё/е variant and its lemma form (pymorphy3)."""
    w = norm_text(words).strip()
    out = [w]
    try:
        from engine.text import _analyzer
        m = _analyzer()
        if m:
            out.append(" ".join(m.parse(x)[0].normal_form for x in w.split()))
    except Exception:  # noqa: BLE001
        pass
    return list(dict.fromkeys(x.replace("ё", "е") for x in out if x))


def _article(row) -> dict:
    rid, lang, title, intro, body, sections, url = row
    text = _unz(body)
    intro_, secs = _sections(text.replace("\n\n== ", "\n== ").replace(" ==\n", " ==\n"))
    return {"id": rid, "lang": lang, "title": title, "url": url, "site": urlsplit_host(url), "text": text[:20000],
            "intro": intro, "sections": json.loads(sections or "[]"), "parts": [[h, b[:6000]] for h, b in secs[:14]],
            "license": WIKI_LICENSE}


def urlsplit_host(url: str) -> str:
    m = re.match(r"https?://([^/]+)", url or "")
    return m.group(1) if m else ""


_COLS = "e.id, e.lang, e.title, e.intro, e.body, e.sections, e.url"


def encyclopedia(query: str, lang: str = "ru", n: int = 2, exclude: tuple = (), loose: bool = True) -> list[dict]:
    """The best n local articles: an exact title / redirect match first, then FTS5 bm25 (title weighted ×8)."""
    con = _db()
    if con is None:
        return []
    topic = topic_words(query) or query
    langs = ("kk", "ru") if lang in ("kz", "kk") else ("ru", "kk")
    picked, seen = [], set(exclude)
    try:
        for a in _normal(topic):
            for row in con.execute(f"SELECT {_COLS} FROM alias a JOIN encyclopedia e ON e.id = a.id WHERE a.alias_lc = ? "
                                   "ORDER BY e.lang = ? DESC LIMIT 2", (a, langs[0])):
                if row[0] not in seen:
                    seen.add(row[0])
                    picked.append(row)
        terms = _fts_terms(topic)
        tstems = set(terms)
        for op in (("AND", "OR") if loose else ("AND", "OR-title")):
            if len(picked) >= n or not terms:
                break
            rows = con.execute(f"SELECT {_COLS}, bm25(encyclopedia_fts, 8.0, 1.0) AS s FROM encyclopedia_fts "
                               "JOIN encyclopedia e ON e.id = encyclopedia_fts.rowid WHERE encyclopedia_fts MATCH ? "
                               "ORDER BY s LIMIT ?", (_match(terms, op[:3].strip("-")), n * 4)).fetchall()
            if op == "OR-title":                     # strict mode: a loose hit counts only if its TITLE shares a word
                from engine.text import tokens
                rows = [r for r in rows if tstems & set(tokens(r[2]))]
            rows.sort(key=lambda r: (r[1] != langs[0], r[-1]))
            for row in rows:
                if row[0] not in seen and len(picked) < n:
                    seen.add(row[0])
                    picked.append(row[:7])
        return [_article(r) for r in picked[:n]]
    except sqlite3.Error:
        return []
    finally:
        con.close()


def dictionary(word: str, lang: str = "ru") -> dict | None:
    con = _db()
    if con is None:
        return None
    langs = ("kk", "ru") if lang in ("kz", "kk") else ("ru", "kk")
    try:
        for w in _normal(word) + [norm_text(word)]:
            for lg in langs:
                for cand in dict.fromkeys([w, w.replace("е", "ё")] if "е" in w else [w]):
                    r = con.execute("SELECT word, data, url, lang FROM dictionary WHERE lang = ? AND word = ?", (lg, cand)).fetchone()
                    if r:
                        d = json.loads(_unz(r[1]))
                        return {**d, "examples": d.get("examples", []), "word": r[0], "url": r[2],
                                "site": urlsplit_host(r[2]), "license": WIKI_LICENSE, "lang": r[3]}
    except sqlite3.Error:
        return None
    finally:
        con.close()
    return None


def neighbours(query: str, k: int = 4, exclude: tuple = ()) -> list[str]:
    """Titles of the nearest articles / words for a loose query — for an honest «рядом в базе …» when the fact is missing."""
    con = _db()
    if con is None:
        return []
    terms = _fts_terms(topic_words(query) or query)
    if not terms:
        return []
    try:
        rows = con.execute("SELECT e.title FROM encyclopedia_fts JOIN encyclopedia e ON e.id = encyclopedia_fts.rowid "
                           "WHERE encyclopedia_fts MATCH ? ORDER BY bm25(encyclopedia_fts, 8.0, 1.0) LIMIT ?",
                           (_match(terms, "OR"), k + len(exclude))).fetchall()
        return [r[0] for r in rows if r[0] not in exclude][:k]
    except sqlite3.Error:
        return []
    finally:
        con.close()


def persona(query: str, k: int = 3, kinds: tuple = ("persona", "platform", "post")) -> list[dict]:
    """[{title, text, url, site, kind}] from persona_core (theses), the platform docs and the public Arnur posts."""
    con = _db()
    if con is None:
        return []
    terms = _fts_terms(query, 10)
    try:
        q = f"SELECT p.title, p.body, p.url, p.kind FROM persona p WHERE p.kind IN ({','.join('?' * len(kinds))})"
        if terms:
            rows = con.execute(f"SELECT p.title, p.body, p.url, p.kind FROM persona_fts JOIN persona p ON p.id = persona_fts.rowid "
                               f"WHERE persona_fts MATCH ? AND p.kind IN ({','.join('?' * len(kinds))}) "
                               "ORDER BY bm25(persona_fts, 4.0, 1.0) LIMIT ?", (_match(terms, "OR"), *kinds, k)).fetchall()
        else:
            rows = con.execute(q + " LIMIT ?", (*kinds, k)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    return [{"title": r[0], "text": r[1], "url": r[2], "site": "khalen-k.com", "kind": r[3]} for r in rows]


def persona_all(kinds: tuple = ("persona",)) -> list[dict]:
    con = _db()
    if con is None:
        return []
    try:
        rows = con.execute(f"SELECT title, body, url, kind FROM persona WHERE kind IN ({','.join('?' * len(kinds))})", kinds).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    return [{"title": r[0], "text": r[1], "url": r[2], "site": "khalen-k.com", "kind": r[3]} for r in rows]


def library(query: str, k: int = 3, kinds: tuple | None = None) -> list[dict]:
    """Back-compat: the persona / platform part of the library (V2.1 callers)."""
    if kinds and "wiki" in kinds:
        return [{**a, "kind": "wiki"} for a in encyclopedia(query, "ru", k)]
    return persona(query, k, tuple(k_ for k_ in (kinds or ("persona", "platform", "post")) if k_ != "wiki") or ("platform",))


def library_entry(title: str, kind: str) -> dict | None:
    if kind == "dict":
        d = dictionary(title)
        return {"title": title, "text": json.dumps(d, ensure_ascii=False), "url": d["url"], "site": d["site"],
                "kind": "dict", "license": WIKI_LICENSE} if d else None
    return None
