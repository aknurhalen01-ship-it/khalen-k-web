"""Build data/golden_library.db — the local «Золотая библиотека» (SQLite FTS5 + bm25, read from disk, not RAM).

Sources (all public):
  * platform  — backend/library/*.md: what Khalen AI is, how it works, its principles and author (one doc per «# »);
  * post      — the author's public «Arnur» posts (khalen.db arnur_posts; the same text the site shows to everyone,
                passed through pii.scrub_basic once more);
  * wiki      — encyclopedic intros (+ the first sections) of the Wikipedia «vital articles» list (RU) and their KK
                counterparts (langlinks), plus backend/library/seed_topics.txt; official MediaWiki API, CC BY-SA 4.0;
  * dict      — Wiktionary meanings / synonyms / etymology for backend/library/seed_words.txt + the most frequent nouns
                of the collected intros (pymorphy3), CC BY-SA 4.0.
Polite: one request at a time, a pause between requests, maxlag=5, an honest User-Agent with the site URL.

  python build_library.py [--out data/golden_library.db] [--topics 1500] [--words 800] [--offline]
--offline builds only platform + posts (no network) — used by the tests."""
import argparse
import collections
import glob
import json
import os
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

UA = os.environ.get("WEB_USER_AGENT", "Mozilla/5.0 (compatible; KhalenK-Search/2.0; +https://khalen-k.com)")
VITAL = "Википедия:Список статей, которые должны быть во всех языковых версиях"
LICENSE = "CC BY-SA 4.0"
PAUSE = 0.25

SCHEMA = """
CREATE TABLE docs (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, lang TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
                   url TEXT, site TEXT, license TEXT);
CREATE UNIQUE INDEX docs_kind_title ON docs(kind, lang, title);
CREATE VIRTUAL TABLE docs_fts USING fts5(title, body, content='docs', content_rowid='id',
                                         tokenize='unicode61 remove_diacritics 2');
CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
"""


def api(host: str, **params) -> dict:
    params.update(format="json", formatversion="2", maxlag="5")
    url = f"https://{host}/w/api.php?" + urllib.parse.urlencode(params)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=20) as r:
                data = json.loads(r.read())
            if (data.get("error") or {}).get("code") == "maxlag":
                time.sleep(5)
                continue
            time.sleep(PAUSE)
            return data
        except (OSError, ValueError):
            time.sleep(2 * (attempt + 1))
    return {}


def put(con, kind, lang, title, body, url="", site="", lic=""):
    body = (body or "").strip()
    if len(body) < 40:
        return False
    con.execute("INSERT OR REPLACE INTO docs (kind, lang, title, body, url, site, license) VALUES (?,?,?,?,?,?,?)",
                (kind, lang, title.strip()[:300], body[:24000], url, site, lic))
    return True


def platform_docs(con) -> int:
    n = 0
    for path in sorted(glob.glob(os.path.join(HERE, "library", "*.md"))):
        text = open(path, encoding="utf-8").read()
        for block in re.split(r"(?m)^# ", text):
            if block.strip():
                title, _, body = block.partition("\n")
                n += put(con, "platform", "ru", title, body, "https://khalen-k.com/", "khalen-k.com")
    return n


def arnur_posts(con, db: str) -> int:
    if not os.path.exists(db):
        return 0
    from pii import scrub_basic
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = src.execute("SELECT id, lang, title, body FROM arnur_posts ORDER BY id").fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        src.close()
    n = 0
    for pid, lang, title, body in rows:
        body = scrub_basic(body or "")[0]
        n += put(con, "post", "kk" if lang == "kk" else "ru", title or f"Arnur #{pid}", body,
                 f"https://khalen-k.com/arnur#post-{pid}", "khalen-k.com · Arnur")
    return n


def _sections(text: str, keep: int = 2) -> str:
    parts = re.split(r"\n(={2,4})\s*(.+?)\s*\1\n", "\n" + (text or ""))
    out = [parts[0].strip()]
    for i in range(1, len(parts) - 2, 3):
        head, body = parts[i + 1].strip(), parts[i + 2].strip()
        if re.match(r"(Примечания|Литература|Ссылки|См\. также|Источники|Сілтемелер|Дереккөздер|Галерея)", head) or not body:
            continue
        out.append(f"{head}. {body[:2500]}")
        if len(out) > keep:
            break
    return "\n".join(out)


def wiki_titles(limit: int) -> list[str]:
    titles, cont = [], {}
    while len(titles) < limit:
        d = api("ru.wikipedia.org", action="query", prop="links", titles=VITAL, plnamespace=0, pllimit=500, **cont)
        pages = (d.get("query") or {}).get("pages") or []
        titles += [x["title"] for p in pages for x in p.get("links", [])]
        cont = d.get("continue") or {}
        if not cont:
            break
        cont = {k: v for k, v in cont.items() if k != "continue"}
    seeds = os.path.join(HERE, "library", "seed_topics.txt")
    if os.path.exists(seeds):
        titles = [t.strip() for t in open(seeds, encoding="utf-8") if t.strip() and not t.startswith("#")] + titles
    return list(dict.fromkeys(titles))[:limit]


def wiki_docs(con, titles: list[str]) -> tuple[int, list[str]]:
    n, intros = 0, []
    host = "ru.wikipedia.org"
    for i, t in enumerate(titles):
        d = api(host, action="query", prop="extracts|langlinks", explaintext=1, exsectionformat="wiki", redirects=1,
                lllang="kk", titles=t)
        pages = (d.get("query") or {}).get("pages") or []
        if not pages or pages[0].get("missing"):
            continue
        p = pages[0]
        body = _sections(p.get("extract", "")[:40000])
        title = p.get("title", t)
        if put(con, "wiki", "ru", title, body, f"https://{host}/wiki/{urllib.parse.quote(title.replace(' ', '_'))}", host, LICENSE):
            n += 1
            intros.append(body[:3000])
        kk = [x.get("title") for x in p.get("langlinks", []) if x.get("lang") == "kk"]
        if kk and kk[0]:
            d2 = api("kk.wikipedia.org", action="query", prop="extracts", explaintext=1, exsectionformat="wiki",
                     redirects=1, titles=kk[0])
            p2 = ((d2.get("query") or {}).get("pages") or [{}])[0]
            n += put(con, "wiki", "kk", p2.get("title", kk[0]), _sections(p2.get("extract", "")[:30000], keep=1),
                     f"https://kk.wikipedia.org/wiki/{urllib.parse.quote(kk[0].replace(' ', '_'))}", "kk.wikipedia.org", LICENSE)
        if i and i % 100 == 0:
            con.commit()
            print("library: wiki", i, "/", len(titles), flush=True)
    return n, intros


def frequent_nouns(intros: list[str], k: int) -> list[str]:
    from engine.text import _analyzer
    morph = _analyzer()
    cnt = collections.Counter()
    for w in re.findall(r"[а-яё]{5,}", " ".join(intros).lower()):
        cnt[w] += 1
    out = []
    for w, _ in cnt.most_common(k * 6):
        p = morph.parse(w)[0] if morph else None
        if p and p.tag.POS == "NOUN" and p.score > 0.5:
            out.append(p.normal_form)
        if len(set(out)) >= k:
            break
    return list(dict.fromkeys(out))


def dict_docs(con, words: list[str]) -> int:
    from engine.knowledge_sources import parse_wiktionary
    n = 0
    for i, w in enumerate(words):
        d = api("ru.wiktionary.org", action="query", prop="extracts", explaintext=1, exsectionformat="wiki", redirects=1, titles=w)
        p = ((d.get("query") or {}).get("pages") or [{}])[0]
        x = parse_wiktionary(p.get("extract", "")) if p.get("extract") else None
        if not x or not x["meanings"]:
            continue
        body = json.dumps(x, ensure_ascii=False)
        n += put(con, "dict", "ru", w, body, f"https://ru.wiktionary.org/wiki/{urllib.parse.quote(w)}", "ru.wiktionary.org", LICENSE)
        if i and i % 100 == 0:
            con.commit()
            print("library: dict", i, "/", len(words), flush=True)
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    data = os.path.dirname(os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db"))
    ap.add_argument("--out", default=os.path.join(data, "golden_library.db"))
    ap.add_argument("--khalen-db", default=os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db"))
    ap.add_argument("--topics", type=int, default=1500)
    ap.add_argument("--words", type=int, default=800)
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args(argv)
    tmp = a.out + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    t0 = time.time()
    counts = {"platform": platform_docs(con), "post": arnur_posts(con, a.khalen_db)}
    if not a.offline:
        counts["wiki"], intros = wiki_docs(con, wiki_titles(a.topics))
        seeds = os.path.join(HERE, "library", "seed_words.txt")
        words = [w.strip().lower() for w in open(seeds, encoding="utf-8") if w.strip() and not w.startswith("#")] \
            if os.path.exists(seeds) else []
        words = list(dict.fromkeys(words + frequent_nouns(intros, max(0, a.words - len(words)))))[:a.words]
        counts["dict"] = dict_docs(con, words)
    con.execute("INSERT INTO docs_fts(docs_fts) VALUES ('rebuild')")
    con.execute("INSERT INTO meta VALUES ('built', ?), ('counts', ?)",
                (time.strftime("%Y-%m-%dT%H:%M:%S"), json.dumps(counts)))
    con.commit()
    con.execute("INSERT INTO docs_fts(docs_fts) VALUES ('optimize')")
    con.commit()
    con.execute("VACUUM")
    con.close()
    os.replace(tmp, a.out)
    print("library: built", counts, f"{os.path.getsize(a.out) / 1e6:.1f} MB", f"{time.time() - t0:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
