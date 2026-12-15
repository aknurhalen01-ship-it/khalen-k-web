"""Build data/golden_library.db — Khalen AI's offline memory on NVMe (SQLite FTS5 + bm25, zstd, read through mmap).

Tables (V3.0):
  encyclopedia(id, lang, title, intro, body zstd, sections json, url)  + encyclopedia_fts (contentless: title+aliases, text)
  alias(alias_lc, id)                                                   redirects: «Электромотор» -> «Электрический двигатель»
  dictionary(id, lang, word, data zstd json, url)                       + dictionary_fts (contentless: word, meanings)
  persona(id, kind, title, body, url)                                   + persona_fts — persona_core.md theses, platform docs,
                                                                          the author's public Arnur posts
  meta(k, v)

Sources, fetched ONLY at build time (the runtime is offline, OFFLINE_KNOWLEDGE=1):
  * RU Wikipedia «10 000 vital articles» (+ seed_topics.txt) — full plain extracts, their redirects as aliases, the KK
    counterparts (langlinks) as intros; CC BY-SA 4.0;
  * RU Wiktionary — wikitext of up to --words lemmas (the most frequent lemmas of the collected encyclopedia + seed_words.txt),
    50 pages per request, parsed: meanings, synonyms, antonyms, hypernyms, etymology, set phrases;
  * KK Wiktionary — every article (generator=allpages, 50 per request), the «Қазақша» meanings.
Polite: strictly serial, a pause between requests, maxlag=5, an honest User-Agent. Run it niced:
  nice -n 19 ionice -c 3 python build_library.py [--articles 12000] [--words 32000] [--kk-words 15000] [--offline]
--offline: persona only (no network) — what the tests build."""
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
PAUSE = 0.12
LEVEL = 10

SCHEMA = """
CREATE TABLE encyclopedia (id INTEGER PRIMARY KEY, lang TEXT NOT NULL, title TEXT NOT NULL, intro TEXT NOT NULL,
                           body BLOB NOT NULL, sections TEXT NOT NULL DEFAULT '[]', url TEXT NOT NULL);
CREATE UNIQUE INDEX enc_title ON encyclopedia(lang, title);
CREATE TABLE alias (alias_lc TEXT NOT NULL, id INTEGER NOT NULL, PRIMARY KEY (alias_lc, id)) WITHOUT ROWID;
CREATE VIRTUAL TABLE encyclopedia_fts USING fts5(title, text, content='', tokenize='unicode61 remove_diacritics 2');
CREATE TABLE dictionary (id INTEGER PRIMARY KEY, lang TEXT NOT NULL, word TEXT NOT NULL, data BLOB NOT NULL, url TEXT NOT NULL);
CREATE UNIQUE INDEX dict_word ON dictionary(lang, word);
CREATE VIRTUAL TABLE dictionary_fts USING fts5(word, text, content='', tokenize='unicode61 remove_diacritics 2');
CREATE TABLE persona (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, url TEXT NOT NULL);
CREATE VIRTUAL TABLE persona_fts USING fts5(title, body, content='persona', content_rowid='id',
                                            tokenize='unicode61 remove_diacritics 2');
CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);
"""


def _z():
    import zstandard
    return zstandard.ZstdCompressor(level=LEVEL)


# ---------------------------------------------------------------- writing (also used by the tests with synthetic data)
class _Con(sqlite3.Connection):
    zc = None


def create(path: str) -> sqlite3.Connection:
    if os.path.exists(path):
        os.remove(path)
    con = sqlite3.connect(path, factory=_Con)
    con.executescript(SCHEMA)
    con.zc = _z()
    return con


def add_article(con, lang, title, text, url, aliases=(), sections=None) -> int | None:
    intro, secs = split_sections(text)
    if len(intro) + sum(len(b) for _, b in secs) < 120:
        return None
    body = intro + "".join(f"\n\n== {h} ==\n{b}" for h, b in secs)
    cur = con.execute("INSERT OR IGNORE INTO encyclopedia (lang, title, intro, body, sections, url) VALUES (?,?,?,?,?,?)",
                      (lang, title, intro[:4000], con.zc.compress(body[:24000].encode()),
                       json.dumps(sections or [h for h, _ in secs][:14], ensure_ascii=False), url))
    if not cur.rowcount:
        return None
    rid = cur.lastrowid
    names = list(dict.fromkeys([title] + [a for a in aliases if a]))
    con.executemany("INSERT OR IGNORE INTO alias VALUES (?, ?)", [(a.lower().replace("ё", "е"), rid) for a in names])
    con.execute("INSERT INTO encyclopedia_fts (rowid, title, text) VALUES (?, ?, ?)", (rid, " ".join(names), body[:24000]))
    return rid


def add_word(con, lang, word, data: dict, url) -> bool:
    if not data.get("meanings"):
        return False
    cur = con.execute("INSERT OR IGNORE INTO dictionary (lang, word, data, url) VALUES (?,?,?,?)",
                      (lang, word, con.zc.compress(json.dumps(data, ensure_ascii=False).encode()), url))
    if cur.rowcount:
        con.execute("INSERT INTO dictionary_fts (rowid, word, text) VALUES (?, ?, ?)",
                    (cur.lastrowid, word, " ".join(data["meanings"] + data.get("synonyms", []))))
    return bool(cur.rowcount)


def add_persona(con, kind, title, body, url) -> bool:
    body = (body or "").strip()
    if len(body) < 40:
        return False
    cur = con.execute("INSERT INTO persona (kind, title, body, url) VALUES (?,?,?,?)", (kind, title.strip()[:300], body[:24000], url))
    con.execute("INSERT INTO persona_fts (rowid, title, body) VALUES (?, ?, ?)", (cur.lastrowid, title.strip(), body[:24000]))
    return True


def finish(con, counts: dict, out: str, tmp: str) -> None:
    for t in ("encyclopedia_fts", "dictionary_fts", "persona_fts"):
        con.execute(f"INSERT INTO {t}({t}) VALUES ('optimize')")
    con.execute("INSERT OR REPLACE INTO meta VALUES ('built', ?), ('counts', ?)",
                (time.strftime("%Y-%m-%dT%H:%M:%S"), json.dumps(counts)))
    con.commit()
    con.execute("VACUUM")
    con.close()
    os.replace(tmp, out)


# ---------------------------------------------------------------- parsing
_NOISE_SEC = re.compile(r"^(Примечания|Литература|Ссылки|См\. также|Источники|Сілтемелер|Дереккөздер|Галерея|Комментарии|"
                        r"Библиография|Фильмография|Дискография|Награды)", re.I)


def split_sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    parts = re.split(r"\n(={2,4})\s*(.+?)\s*\1\n", "\n" + (text or ""))
    intro, out = parts[0].strip(), []
    for i in range(1, len(parts) - 2, 3):
        head, body = parts[i + 1].strip(), parts[i + 2].strip()
        if body and not _NOISE_SEC.match(head):
            out.append((head, body[:5000]))
    return intro, out[:16]


def _strip_templates(s: str) -> str:
    out, depth, i = [], 0, 0
    while i < len(s):
        if s.startswith("{{", i):
            depth += 1
            i += 2
        elif s.startswith("}}", i) and depth:
            depth -= 1
            i += 2
        else:
            if not depth:
                out.append(s[i])
            i += 1
    return "".join(out)


_LABEL = re.compile(r"\{\{([а-яёa-z\-]{2,14}\.)(?:\|[^{}]*)?\}\}", re.I)


def clean_wikitext(s: str) -> str:
    s = re.sub(r"\{\{пример\|.*", "", s)                       # examples (often nested) — the whole tail
    s = _LABEL.sub(lambda m: m.group(1) + " ", s)               # {{юр.|ru}} -> «юр.»
    s = _strip_templates(s)
    s = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", s)
    s = re.sub(r"'{2,}|<[^>]+>|\[\d+\]", "", s)
    return " ".join(s.split()).strip(" ;,:#*")


def _section(text: str, name: str) -> str:
    m = re.search(r"\n=+\s*" + name + r"\s*=+\n(.*?)(?=\n=+[^=\n]+=+\n|\Z)", text, re.S)
    return m.group(1) if m else ""


def parse_ru_wikitext(wt: str) -> dict:
    """ru.wiktionary wikitext -> {meanings, synonyms, antonyms, hypernyms, etymology, phrases} (the Russian section)."""
    m = re.search(r"^= \{\{-ru-\}\} =\s*$", wt or "", re.M)
    if not m:
        return {}
    ru = wt[m.end():]
    nxt = re.search(r"^= \{\{-[a-z-]+-\}\} =\s*$", ru, re.M)
    ru = "\n" + (ru[:nxt.start()] if nxt else ru)

    def items(name, k):
        out = []
        for ln in _section(ru, name).splitlines():
            if ln.startswith("#") or ln.startswith("*"):
                c = clean_wikitext(ln.lstrip("#*: "))
                if 2 < len(c) < 400 and c not in ("—", "-", "?") and c not in out:
                    out.append(c)
        return out[:k]

    ety = clean_wikitext(" ".join(_section(ru, "Этимология").split("\n")[:3]))
    phrases = [y for y in (clean_wikitext(x) for x in re.findall(r"^\*\s*(.+)$", _section(ru, r"Фразеологизмы и устойчивые сочетания"), re.M)) if y]
    syn = [x for x in ", ".join(items("Синонимы", 6)).split(", ") if x]
    return {"meanings": items("Значение", 8), "synonyms": list(dict.fromkeys(syn))[:10], "antonyms": items("Антонимы", 4),
            "hypernyms": items("Гиперонимы", 4), "etymology": ety[:600] if len(ety) > 15 else "", "phrases": phrases[:8]}


def parse_kk_wikitext(wt: str) -> dict:
    m = re.search(r"^==\s*Қазақша\s*==\s*$", wt or "", re.M)
    body = (wt[m.end():] if m else wt or "")
    body = re.split(r"^==[^=].*==\s*$", body, flags=re.M)[0]
    means = []
    for ln in body.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith(("=", "[[Санат", "{{", "|", "}}", "Аудармалары")) or ":" in ln[:25] and ln.endswith(":"):
            continue
        c = clean_wikitext(ln.lstrip("#*: "))
        if 15 < len(c) < 400 and " " in c and c not in means:
            means.append(c)
        if len(means) >= 6:
            break
    return {"meanings": means, "synonyms": [], "antonyms": [], "hypernyms": [], "etymology": "", "phrases": []}


# ---------------------------------------------------------------- network (build time only)
def api(host: str, **params) -> dict:
    params.update(format="json", formatversion="2", maxlag="5")
    url = f"https://{host}/w/api.php?" + urllib.parse.urlencode(params)
    for attempt in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
                data = json.loads(r.read())
            if (data.get("error") or {}).get("code") == "maxlag":
                time.sleep(5)
                continue
            time.sleep(PAUSE)
            return data
        except (OSError, ValueError):
            time.sleep(3 * (attempt + 1))
    return {}


def vital_titles(limit: int) -> list[str]:
    pages = [p["title"] for p in (api("ru.wikipedia.org", action="query", list="allpages", apnamespace=4, aplimit=100,
                                      apprefix=VITAL.split(":", 1)[1] + "/10000/").get("query") or {}).get("allpages", [])]
    titles = []
    seeds = os.path.join(HERE, "library", "seed_topics.txt")
    if os.path.exists(seeds):
        titles += [t.strip() for t in open(seeds, encoding="utf-8") if t.strip() and not t.startswith("#")]
    for page in [VITAL] + pages:
        cont = {}
        while True:
            d = api("ru.wikipedia.org", action="query", prop="links", titles=page, plnamespace=0, pllimit="max", **cont)
            titles += [x["title"] for p in (d.get("query") or {}).get("pages", []) for x in p.get("links", [])]
            cont = {k: v for k, v in (d.get("continue") or {}).items() if k != "continue"}
            if not cont:
                break
    return list(dict.fromkeys(titles))[:limit]


def _drop_balanced(s: str, start: str, end: str, keep_if=None) -> str:
    out, i, depth, buf = [], 0, 0, []
    while i < len(s):
        if s.startswith(start, i):
            depth += 1
            i += len(start)
            continue
        if depth and s.startswith(end, i):
            depth -= 1
            i += len(end)
            continue
        (buf if depth else out).append(s[i])
        i += 1
    return "".join(out)


_FILE_LINK = re.compile(r"\[\[(Файл|File|Изображение|Image|Категория|Category|Сурет|Санат):", re.I)


def _drop_file_links(s: str) -> str:
    out, i = [], 0
    while True:
        m = _FILE_LINK.search(s, i)
        if not m:
            out.append(s[i:])
            break
        out.append(s[i:m.start()])
        j, depth = m.start(), 0
        while j < len(s):
            if s.startswith("[[", j):
                depth += 1
                j += 2
            elif s.startswith("]]", j):
                depth -= 1
                j += 2
                if depth == 0:
                    break
            else:
                j += 1
        i = j
    return "".join(out)


def wikitext_to_text(wt: str) -> str:
    """Wikipedia wikitext -> plain text with «== Section ==» headings (templates, refs, tables, files, categories out)."""
    s = re.sub(r"<!--.*?-->", "", wt or "", flags=re.S)
    s = re.sub(r"<ref[^>/]*/>", "", s)
    s = re.sub(r"<ref[^>]*>.*?</ref>", "", s, flags=re.S | re.I)
    s = re.sub(r"<(gallery|math|timeline|syntaxhighlight|score|graph|mapframe)[^>]*>.*?</\1>", "", s, flags=re.S | re.I)
    s = re.sub(r"\{\{(?:нп\d|iw|не переведено \d?|не переведено)\|([^|{}]+)[^{}]*\}\}", r"\1", s, flags=re.I)
    s = re.sub(r"\{\{(?:lang-\w+|langi|s|nobr|comment|abbr)\|([^|{}]+)[^{}]*\}\}", r"\1", s, flags=re.I)
    s = _drop_balanced(s, "{{", "}}")
    s = _drop_balanced(s, "{|", "|}")
    s = _drop_file_links(s)
    s = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", s)
    s = re.sub(r"\[https?://\S+\s+([^\]]+)\]", r"\1", s)
    s = re.sub(r"\[https?://\S+\]", "", s)
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"'{2,}", "", s).replace("&nbsp;", " ").replace("&minus;", "−")
    lines = []
    for ln in s.splitlines():
        ln = ln.strip()
        if not ln or ln[0] in "|{}!" or ln.startswith("__"):
            continue
        if not ln.startswith("="):
            ln = ln.lstrip("*#:; ")
        ln = re.sub(r"\(\s*[;,:]?\s*\)", "", ln)
        ln = re.sub(r"\s+([,.;:])", r"\1", " ".join(ln.split()))
        if ln:
            lines.append(ln)
    return "\n".join(lines)


def encyclopedia(con, titles: list[str]) -> tuple[int, int]:
    """50 articles per request (wikitext -> text), their redirects as aliases, KK counterparts' intros (20 per request)."""
    n_ru = n_kk = 0
    host = "ru.wikipedia.org"
    for b in range(0, len(titles), 50):
        batch = titles[b:b + 50]
        meta = api(host, action="query", prop="redirects|langlinks", titles="|".join(batch), redirects=1, rdlimit="max",
                   rdnamespace=0, lllang="kk", lllimit="max")
        info = {p["title"]: p for p in (meta.get("query") or {}).get("pages", []) if not p.get("missing")}
        texts, cont = {}, {}
        for _ in range(10):
            d = api(host, action="query", prop="revisions", rvprop="content", rvslots="main", redirects=1,
                    titles="|".join(info) or "|".join(batch), **cont)
            for p in (d.get("query") or {}).get("pages", []):
                if p.get("revisions"):
                    texts[p["title"]] = p["revisions"][0]["slots"]["main"].get("content", "")
            cont = {k: v for k, v in (d.get("continue") or {}).items() if k != "continue"}
            if not cont:
                break
        kk_titles = {}
        for t, p in info.items():
            text = wikitext_to_text(texts.get(t, "")[:400000])
            aliases = [r["title"] for r in p.get("redirects", [])][:40]
            if add_article(con, "ru", t, text[:80000], f"https://{host}/wiki/{urllib.parse.quote(t.replace(' ', '_'))}", aliases):
                n_ru += 1
            kk = [x.get("title") for x in p.get("langlinks", []) if x.get("lang") == "kk" and x.get("title")]
            if kk:
                kk_titles[kk[0]] = t
        kl = list(kk_titles)
        for k in range(0, len(kl), 20):
            d = api("kk.wikipedia.org", action="query", prop="extracts", explaintext=1, exintro=1, exlimit=20,
                    titles="|".join(kl[k:k + 20]))
            for pg in (d.get("query") or {}).get("pages", []):
                if pg.get("extract") and add_article(con, "kk", pg["title"], pg["extract"],
                                                     f"https://kk.wikipedia.org/wiki/{urllib.parse.quote(pg['title'].replace(' ', '_'))}",
                                                     [kk_titles.get(pg["title"], "")]):
                    n_kk += 1
        con.commit()
        print("library: encyclopedia", min(b + 50, len(titles)), "/", len(titles), "ru", n_ru, "kk", n_kk, flush=True)
    return n_ru, n_kk


_POS = {"NOUN", "ADJF", "INFN", "ADVB", "VERB"}


def frequent_lemmas(con, k: int) -> list[str]:
    from engine.text import _analyzer
    import zstandard
    dz = zstandard.ZstdDecompressor()
    morph = _analyzer()
    forms = collections.Counter()
    for (blob,) in con.execute("SELECT body FROM encyclopedia WHERE lang = 'ru'"):
        forms.update(re.findall(r"[а-яё]{4,}", dz.decompress(blob).decode()[:8000].lower()))
    lem = collections.Counter()
    for w, c in forms.items():
        if c < 2:
            continue
        p = morph.parse(w)[0]
        if p.tag.POS in _POS and p.score >= 0.3:
            lem[p.normal_form] += c
    return [w for w, _ in lem.most_common(k)]


def ru_dictionary(con, words: list[str]) -> int:
    n = 0
    for b in range(0, len(words), 50):
        d = api("ru.wiktionary.org", action="query", prop="revisions", rvprop="content", rvslots="main", titles="|".join(words[b:b + 50]))
        for p in (d.get("query") or {}).get("pages", []):
            if p.get("missing") or not p.get("revisions"):
                continue
            data = parse_ru_wikitext(p["revisions"][0]["slots"]["main"]["content"])
            if data and add_word(con, "ru", p["title"], data, f"https://ru.wiktionary.org/wiki/{urllib.parse.quote(p['title'])}"):
                n += 1
        if b % 1000 == 0:
            con.commit()
            print("library: dictionary ru", b + 50, "/", len(words), "kept", n, flush=True)
    con.commit()
    return n


def kk_dictionary(con, limit: int) -> int:
    n, cont, seen = 0, {}, 0
    while seen < limit:
        d = api("kk.wiktionary.org", action="query", generator="allpages", gapnamespace=0, gaplimit=50, prop="revisions",
                rvprop="content", rvslots="main", **cont)
        pages = (d.get("query") or {}).get("pages", [])
        for p in pages:
            seen += 1
            if p.get("revisions") and not p["title"].startswith(('"', "«")):
                data = parse_kk_wikitext(p["revisions"][0]["slots"]["main"]["content"])
                if add_word(con, "kk", p["title"], data, f"https://kk.wiktionary.org/wiki/{urllib.parse.quote(p['title'])}"):
                    n += 1
        cont = {k: v for k, v in (d.get("continue") or {}).items() if k != "continue"}
        if not cont or not pages:
            break
        if seen % 2000 < 50:
            con.commit()
            print("library: dictionary kk", seen, "kept", n, flush=True)
    con.commit()
    return n


# ---------------------------------------------------------------- persona core (no network)
def persona(con, khalen_db: str) -> int:
    n = 0
    for path in sorted(glob.glob(os.path.join(HERE, "library", "*.md"))):
        kind = "persona" if "persona" in os.path.basename(path) else "platform"
        for block in re.split(r"(?m)^# ", open(path, encoding="utf-8").read()):
            if block.strip():
                title, _, body = block.partition("\n")
                n += add_persona(con, kind, title, body, "https://khalen-k.com/")
    if os.path.exists(khalen_db):
        from pii import scrub_basic
        src = sqlite3.connect(f"file:{khalen_db}?mode=ro", uri=True)
        try:
            rows = src.execute("SELECT id, title, body FROM arnur_posts ORDER BY id").fetchall()
        except sqlite3.Error:
            rows = []
        finally:
            src.close()
        for pid, title, body in rows:
            n += add_persona(con, "post", title or f"Arnur #{pid}", scrub_basic(body or "")[0], f"https://khalen-k.com/arnur#post-{pid}")
    return n


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    data = os.path.dirname(os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db"))
    ap.add_argument("--out", default=os.path.join(data, "golden_library.db"))
    ap.add_argument("--khalen-db", default=os.environ.get("KHALEN_DB", "/opt/khalen-k/data/khalen.db"))
    ap.add_argument("--articles", type=int, default=12000)
    ap.add_argument("--words", type=int, default=32000)
    ap.add_argument("--kk-words", type=int, default=15000)
    ap.add_argument("--offline", action="store_true")
    a = ap.parse_args(argv)
    tmp = a.out + ".tmp"
    con = create(tmp)
    t0 = time.time()
    counts = {"persona": persona(con, a.khalen_db)}
    if not a.offline:
        counts["encyclopedia_ru"], counts["encyclopedia_kk"] = encyclopedia(con, vital_titles(a.articles))
        seeds = os.path.join(HERE, "library", "seed_words.txt")
        words = [w.strip().lower() for w in open(seeds, encoding="utf-8") if w.strip() and not w.startswith("#")] \
            if os.path.exists(seeds) else []
        words = list(dict.fromkeys(words + frequent_lemmas(con, a.words + 8000)))[:a.words + 8000]
        counts["dictionary_ru"] = ru_dictionary(con, words)
        counts["dictionary_kk"] = kk_dictionary(con, a.kk_words)
    finish(con, counts, a.out, tmp)
    print("library: built", counts, f"{os.path.getsize(a.out) / 1e6:.1f} MB", f"{time.time() - t0:.0f} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
