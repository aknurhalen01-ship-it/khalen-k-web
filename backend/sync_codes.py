"""Download 6 codes of the RK from adilet.zan.kz (RU + KZ) and build /opt/khalen-k/data/codes_rk.db.

    venv/bin/python sync_codes.py [--only tk,appk] [--db PATH]

Source: the official JSON API of the adilet site (the same one its pages use):
    https://adilet.zan.kz/api/documents/by-ngr/<NGR>?language=rus|kaz  -> document.text_content (HTML)
adilet.zan.kz sends its TLS certificate WITHOUT the intermediate CA, so the intermediate
(GoGetSSL G2 TLS RSA4096 SHA256 2022 CA-1, issued by DigiCert Global Root G2) is added from
data/adilet_intermediate.pem — verification stays fully on (hostname + chain to a system root).

What is kept from the HTML:
* anchors: <a name="zN"> of article headings and <p id="zN"> of parts -> links `#zN`;
* units: parts «1.», sub-points «1)», including inserted numbers «6-1)», «1-1.», articles «91-1»;
  legal notes «Примечание» / «Ескерту»;
* editorial footnotes (class="note": «Сноска. …», «Статья дополнена…», «(см. стар. ред.)», red
  «Примечание ИЗПИ») go to `amendments`, NOT into the text of the norm;
* «исключен(а)» / «алынып тасталды» units and articles get is_repealed = 1 and stay out of articles_fts;
* every live unit gets a Text Fragment link `{base}#{anchor}:~:text={phrase}`: the phrase is the clean
  text of the unit (no number, no footnotes) extended word by word until it is unique on the page,
  so the browser highlights exactly this sub-point.

Safety: the build goes to <db>.tmp, then PRAGMA integrity_check, the FTS integrity check, every code in
both languages present (> 3000 RU articles in all, per-code minimums) and no shrink below 90 % of the
current index; only then os.replace() swaps it in. Network errors, an incomplete answer from adilet or a
failed check leave the current codes_rk.db untouched (exit code 1). Run weekly by khalen-codes-sync.timer.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
import re
import sqlite3
import ssl
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from pilot_engine import stem_string  # noqa: E402  (same stemmer for the index and the queries)

DATA = os.environ.get("KHALEN_DATA", "/opt/khalen-k/data")
DB_PATH = os.environ.get("CODES_DB", os.path.join(DATA, "codes_rk.db"))
# adilet's intermediate CA: env ADILET_CA -> data/ (server) -> the copy kept in git (deploy/certs/)
CA_CANDIDATES = [os.environ.get("ADILET_CA", ""), os.path.join(DATA, "adilet_intermediate.pem"),
                 os.path.join(HERE, "..", "deploy", "certs", "adilet_intermediate.pem"),
                 "/opt/khalen-k/deploy/certs/adilet_intermediate.pem"]
# a new base replaces the old one only if every code is there in both languages and big enough
MIN_ARTICLES = {"appk": 150, "gk": 1000, "koap": 900, "tk": 200, "kobs": 250, "uk": 400}
MIN_TOTAL_RU = 3000
MAX_SHRINK = 0.90           # and not smaller than 90 % of the current base (a half-broken page is not an update)
API = "https://adilet.zan.kz/api/documents/by-ngr/{ngr}?language={lang}"
PAGE = "https://adilet.zan.kz/{lang}/docs/{ngr}"
UA = "Mozilla/5.0 (compatible; khalen-k-codes-sync/1.0)"
LANGS = ("rus", "kaz")
CODES = {   # code -> (RU name, KZ name, [NGR, …]); NGR checked on adilet (actual editions)
    "appk": ("АППК РК", "ҚР ӘРПК", ["K2000000350"]),
    "gk": ("ГК РК", "ҚР АК", ["K940001000_", "K990000409_"]),
    "koap": ("КоАП РК", "ҚР ӘҚБтК", ["K1400000235"]),
    "tk": ("Трудовой кодекс РК", "ҚР Еңбек кодексі", ["K1500000414"]),
    "kobs": ("Кодекс о браке и семье", "Неке және отбасы кодексі", ["K1100000518"]),
    "uk": ("УК РК", "ҚР ҚК", ["K1400000226"]),
}

NUM = r"\d+(?:-\d+)*"
RX_ART_RU = re.compile(r"^Статья\s+(" + NUM + r")\.?\s*(.*)$", re.S)
RX_ART_KZ = re.compile(r"^(" + NUM + r")-бап\.?\s*(.*)$", re.S)
RX_SUB = re.compile(r"^(" + NUM + r")\)\s*")
RX_PART = re.compile(r"^(" + NUM + r")\.\s+")
RX_LAWNOTE = re.compile(r"^(Примечани[ея]|Ескерту|Ескертпе)\b")
RX_REPEALED = re.compile(r"^(?:" + NUM + r"[.)]\s*)?(?:исключ[её]н[аоы]?|утратил[аио]? силу|алынып тасталды|күші жойылды)\b", re.I)
RX_OLD = re.compile(r"\s*\((?:см\.?\s*стар\.?\s*ред\.?|бұрынғы редакциясын қараңыз|бұр\.?\s*ред\.?\s*қараңыз|"
                    r"бұрынғы ред\.?\s*қараңыз)\)", re.I)
# the date of the amending law («Законом РК от 03.06.2026», «ҚР 2026.06.03 … Заңымен»), not «вводится в действие с 01.01.2030»
RX_DATE_RU = re.compile(r"\bот\s+(\d{2})\.(\d{2})\.(\d{4})")
RX_DATE_KZ = re.compile(r"\bҚР\s+(\d{4})\.(\d{2})\.(\d{2})")


BLOCK_TAGS = ("p", "h1", "h2", "h3", "h4", "h5", "h6")


def ssl_context() -> ssl.SSLContext:
    """System roots + adilet's intermediate CA; hostname and chain are still fully verified."""
    ctx = ssl.create_default_context()
    for p in CA_CANDIDATES:
        if p and os.path.isfile(p):
            ctx.load_verify_locations(p)
            break
    return ctx


class ValidationError(RuntimeError):
    pass


def validate(tmp: str, db_path: str, only) -> dict:
    """PRAGMA integrity_check + FTS integrity + every code/language present and big enough."""
    conn = sqlite3.connect(tmp)
    try:
        ic = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if ic != "ok":
            raise ValidationError(f"integrity_check: {ic}")
        conn.execute("INSERT INTO articles_fts(articles_fts) VALUES ('integrity-check')")
        counts = {(c, lg): n for c, lg, n in conn.execute(
            "SELECT a.code, a.lang, COUNT(DISTINCT a.id) FROM articles a JOIN units u ON u.article_id = a.id "
            "WHERE u.is_repealed = 0 GROUP BY a.code, a.lang")}
        fts = conn.execute("SELECT COUNT(*) FROM articles_fts").fetchone()[0]
    finally:
        conn.close()
    want = [c for c in CODES if not only or c in only]
    for code in want:
        for lg in LANGS:
            n = counts.get((code, lg), 0)
            if n < MIN_ARTICLES[code]:
                raise ValidationError(f"{code}/{lg}: {n} articles < {MIN_ARTICLES[code]}")
    total_ru = sum(n for (c, lg), n in counts.items() if lg == "rus")
    if not only and total_ru < MIN_TOTAL_RU:
        raise ValidationError(f"total RU articles {total_ru} < {MIN_TOTAL_RU}")
    if only and os.path.abspath(db_path) == os.path.abspath(DB_PATH):
        raise ValidationError("--only builds a partial base: it never replaces the main codes_rk.db (use --db)")
    if os.path.isfile(db_path) and not only:
        try:
            old = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            old_fts = old.execute("SELECT COUNT(*) FROM articles_fts").fetchone()[0]
            old.close()
        except sqlite3.Error:
            old_fts = 0                         # the old base is unreadable: any valid new one is better
        if old_fts and fts < old_fts * MAX_SHRINK:
            raise ValidationError(f"index shrank: {fts} units vs {old_fts} in the current base")
    return {"integrity": ic, "fts_units": fts, "articles_ru": total_ru,
            "articles_kz": sum(n for (c, lg), n in counts.items() if lg == "kaz")}


def fetch(ngr: str, lang: str, ctx) -> dict:
    req = urllib.request.Request(API.format(ngr=ngr, lang=lang), headers={"User-Agent": UA, "Accept": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=90, context=ctx) as r:
                return json.loads(r.read().decode("utf-8"))["document"]
        except Exception as e:                 # noqa: BLE001  (network: retry, then give up)
            if attempt == 2:
                raise
            print(f"  retry {ngr}/{lang}: {e}", flush=True)
            time.sleep(5 * (attempt + 1))


def clean(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


class Blocks(HTMLParser):
    """HTML of a code -> list of blocks {kind: p|note, id, anchors, text, inline_notes}."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.cur, self.note_depth, self.inline = [], None, 0, None
        self.pending = []

    def _flush(self):
        if self.cur is not None:
            self.cur["text"] = clean(self.cur["text"])
            self.cur["inline_notes"] = [clean(x) for x in self.cur["inline_notes"] if clean(x)]
            if self.cur["text"] or self.cur["anchors"]:
                self.blocks.append(self.cur)
        self.cur = None

    def _new(self, kind, ident=None):
        self._flush()
        self.cur = {"kind": kind, "id": ident, "anchors": list(self.pending), "text": "", "inline_notes": []}
        self.pending = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = (a.get("class") or "").lower()
        is_note = (tag in ("span", "p", "div") and "note" in cls.split()) or (tag == "font" and (a.get("color") or "").upper() == "#FF0000")
        if tag in BLOCK_TAGS and not is_note:      # GK / UK put article headings in <h3 id="zN">
            self._new("p", a.get("id"))
        elif is_note:
            if self.cur is not None and self.cur["kind"] == "p" and tag != "p" and self.note_depth == 0:
                self.cur["inline_notes"].append("")       # a footnote inside a paragraph
                self.inline = True
            elif self.note_depth == 0:
                self._new("note", a.get("id"))
            self.note_depth += 1
        elif tag in ("span", "font") and self.note_depth:
            self.note_depth += 1
        elif tag == "a" and a.get("name"):
            (self.cur["anchors"] if self.cur is not None else self.pending).append(a["name"])
        elif tag == "br":
            self.handle_data(" ")

    def handle_endtag(self, tag):
        if tag in ("span", "font", "p", "div") and self.note_depth:
            self.note_depth -= 1
            if self.note_depth == 0:
                if self.inline:
                    self.inline = None
                elif self.cur is not None and self.cur["kind"] == "note":
                    self._flush()
            if tag != "p":
                return
        if tag in BLOCK_TAGS and self.cur is not None and self.cur["kind"] == "p":
            self._flush()

    def handle_data(self, data):
        if self.cur is None:
            if not data.strip():
                return
            self._new("loose")
        if self.inline:
            self.cur["inline_notes"][-1] += data
        else:
            self.cur["text"] += data

    def close(self):
        super().close()
        self._flush()
        return self.blocks


def last_date(texts) -> str | None:
    best = None
    for t in texts:
        for d, m, y in RX_DATE_RU.findall(t):
            best = max(best or "", f"{y}-{m}-{d}")
        for y, m, d in RX_DATE_KZ.findall(t):
            best = max(best or "", f"{y}-{m}-{d}")
    today = dt.date.today().isoformat()
    return best if best and best <= today else None


def num_sort(num: str) -> float:
    p = [int(x) for x in num.split("-")]
    return p[0] + sum(x / (1000 ** (i + 1)) for i, x in enumerate(p[1:]))


def fragment_phrase(words: list[str], shingles: Counter, k: int = 6, cap: int = 24) -> str:
    """Shortest prefix (>= k words) of the unit that contains a k-word shingle occurring once on the
    page: the phrase is then unique, so the browser highlights this very sub-point."""
    if len(words) <= k:
        return " ".join(words)
    low = [w.lower() for w in words]
    for n in range(k, min(len(words), cap) + 1):
        if shingles.get(hash(" ".join(low[n - k:n])), 0) == 1:
            return " ".join(words[:n])
    return " ".join(words[:min(len(words), cap)])


def text_fragment_url(base: str, anchor: str | None, phrase: str) -> str:
    enc = urllib.parse.quote(phrase, safe="").replace("-", "%2D")   # «-», «,» and «&» are syntax in :~:text=
    return f"{base}#{anchor or ''}:~:text={enc}"


def parse_document(html: str, lang: str):
    parser = Blocks()
    parser.feed(html)
    blocks = parser.close()
    rx_art = RX_ART_RU if lang == "rus" else RX_ART_KZ
    # page words for uniqueness of the highlighted phrase (everything visible: norms and footnotes)
    page = []
    for b in blocks:
        page += b["text"].lower().split()
        for n in b["inline_notes"]:
            page += n.lower().split()
    # int hashes instead of 6-tuples of strings: far less memory on the 2.6 MB КоАП (MemoryMax=350M)
    shingles = Counter(hash(" ".join(page[i:i + 6])) for i in range(max(0, len(page) - 5)))
    del page
    arts, cur, part_anchor = [], None, None
    for b in blocks:
        text = b["text"]
        m = rx_art.match(text) if b["kind"] == "p" else None
        if m and len(text) < 400 and (b["anchors"] or b["id"]):
            title = RX_OLD.sub("", m.group(2)).strip()
            rep = bool(RX_REPEALED.match(title))     # «Исключена …», not «Исключительные случаи …»
            cur = {"num": m.group(1), "title": title, "anchor": (b["anchors"] or [b["id"]])[0], "units": [],
                   "amend": list(b["inline_notes"]), "repealed": rep}
            arts.append(cur)
            part_anchor = cur["anchor"]
            continue
        if cur is None:
            continue
        if b["kind"] in ("note", "loose") and (b["kind"] == "note" or text.startswith("Сноска") or text.startswith("Ескерту. ")):
            (cur["units"][-1]["amend"] if cur["units"] else cur["amend"]).append(text)
            continue
        if b["kind"] != "p" or not text:
            continue
        if text.startswith(("Сноска.", "Сноска ")):
            (cur["units"][-1]["amend"] if cur["units"] else cur["amend"]).append(text)
            continue
        if b["id"]:
            part_anchor = b["id"]
        anchor = b["id"] or (b["anchors"][0] if b["anchors"] else part_anchor)
        amend = list(b["inline_notes"])
        if RX_OLD.search(text):
            amend.append("(см. стар. ред.)" if lang == "rus" else "(бұрынғы редакциясын қараңыз)")
            text = RX_OLD.sub("", text).strip()
        if (m := RX_SUB.match(text)):
            kind, label, body = "sub", m.group(1) + ")", text[m.end():]
        elif (m := RX_PART.match(text)):
            kind, label, body = "part", m.group(1) + ".", text[m.end():]
        elif RX_LAWNOTE.match(text):
            kind, label, body = "note", "", text
        else:
            kind, label, body = "text", "", text
        repealed = cur["repealed"] or bool(RX_REPEALED.match(text)) or bool(RX_REPEALED.match(body))
        cur["units"].append({"kind": kind, "label": label, "anchor": anchor, "text": text, "body": body,
                             "amend": amend, "repealed": repealed,
                             "phrase": "" if repealed else fragment_phrase(body.split(), shingles)})
    return arts


SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE codes (code TEXT, lang TEXT, ngr TEXT, name TEXT, title TEXT, url TEXT, doc_updated_at TEXT,
                    synced_at TEXT, n_articles INTEGER, n_units INTEGER, PRIMARY KEY (code, lang, ngr));
CREATE TABLE articles (id INTEGER PRIMARY KEY, code TEXT, lang TEXT, ngr TEXT, num TEXT, num_sort REAL, title TEXT,
                       anchor TEXT, url TEXT, text TEXT, amendments TEXT, last_amended TEXT, is_repealed INTEGER);
CREATE TABLE units (id INTEGER PRIMARY KEY, article_id INTEGER, code TEXT, lang TEXT, seq INTEGER, kind TEXT,
                    label TEXT, anchor TEXT, text TEXT, amendments TEXT, is_repealed INTEGER, phrase TEXT, url TEXT);
CREATE INDEX units_article ON units(article_id);
CREATE INDEX articles_num ON articles(code, lang, num);
CREATE VIRTUAL TABLE articles_fts USING fts5(title, text, stems, code UNINDEXED, lang UNINDEXED,
                                             tokenize='unicode61 remove_diacritics 2');
"""


def build(db_path: str, only=None) -> dict:
    """Build into <db>.tmp, validate, then os.replace(); on ANY failure the old base stays untouched."""
    tmp = db_path + ".tmp"
    lock = open(db_path + ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)      # one sync at a time
    except OSError:
        raise SystemExit("another sync_codes.py is running")
    try:
        stats = _build_tmp(tmp, only)
        stats["_check"] = validate(tmp, db_path, only)
        fd = os.open(tmp, os.O_RDONLY)
        os.fsync(fd)
        os.close(fd)
        os.chmod(tmp, 0o644)
        os.replace(tmp, db_path)                              # atomic on the same file system
        dfd = os.open(os.path.dirname(os.path.abspath(db_path)), os.O_RDONLY)
        os.fsync(dfd)
        os.close(dfd)
        return stats
    finally:
        for p in (tmp, tmp + "-journal", tmp + "-wal", tmp + "-shm"):
            if os.path.exists(p):
                os.remove(p)
        lock.close()


def _build_tmp(tmp: str, only=None) -> dict:
    ctx = ssl_context()
    if os.path.exists(tmp):
        os.remove(tmp)
    conn = sqlite3.connect(tmp)
    conn.executescript(SCHEMA)
    stats = {}
    for code, (name_ru, name_kz, ngrs) in CODES.items():
        if only and code not in only:
            continue
        for lang in LANGS:
            for ngr in ngrs:
                t0 = time.time()
                doc = fetch(ngr, lang, ctx)
                html = doc.get("text_content") or ""
                doc.pop("text_content", None)
                if len(html) < 10000:
                    raise RuntimeError(f"{code}/{ngr}/{lang}: empty text ({len(html)} chars)")
                arts = parse_document(html, lang)
                kb = len(html) // 1024
                del html
                base = PAGE.format(lang=lang, ngr=ngr)
                n_units = n_live = n_rep = 0
                for a in arts:
                    amend = " | ".join(a["amend"] + [x for u in a["units"] for x in u["amend"]])
                    aid = conn.execute(
                        "INSERT INTO articles (code, lang, ngr, num, num_sort, title, anchor, url, text, amendments, "
                        "last_amended, is_repealed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (code, lang, ngr, a["num"], num_sort(a["num"]), a["title"], a["anchor"], f"{base}#{a['anchor']}",
                         "\n".join(u["text"] for u in a["units"]), amend, last_date(a["amend"] + [x for u in a["units"] for x in u["amend"]]),
                         int(a["repealed"]))).lastrowid
                    for i, u in enumerate(a["units"]):
                        url = text_fragment_url(base, u["anchor"], u["phrase"]) if u["phrase"] else f"{base}#{u['anchor']}"
                        uid = conn.execute(
                            "INSERT INTO units (article_id, code, lang, seq, kind, label, anchor, text, amendments, "
                            "is_repealed, phrase, url) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (aid, code, lang, i, u["kind"], u["label"], u["anchor"], u["text"], " | ".join(u["amend"]),
                             int(u["repealed"]), u["phrase"], url)).lastrowid
                        n_units += 1
                        if u["repealed"]:
                            n_rep += 1
                            continue
                        n_live += 1
                        conn.execute("INSERT INTO articles_fts (rowid, title, text, stems, code, lang) VALUES (?,?,?,?,?,?)",
                                     (uid, a["title"], u["text"], stem_string(a["title"] + " " + a["title"] + " " + u["text"]),
                                      code, lang))
                title = doc.get("title_ru") if lang == "rus" else (doc.get("title_kz") or doc.get("title_ru"))
                conn.execute("INSERT INTO codes VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (code, lang, ngr, name_ru if lang == "rus" else name_kz, title, base, doc.get("updated_at"),
                              dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), len(arts), n_units))
                conn.commit()
                key = f"{code}/{lang}"
                s = stats.setdefault(key, {"articles": 0, "units": 0, "live": 0, "repealed": 0})
                s["articles"] += len(arts)
                s["units"] += n_units
                s["live"] += n_live
                s["repealed"] += n_rep
                print(f"{code:5} {lang} {ngr}: {len(arts)} articles, {n_units} units ({n_rep} repealed), "
                      f"{kb} KB, {time.time() - t0:.1f}s", flush=True)
                time.sleep(1.0)                       # be polite to adilet
    conn.execute("INSERT INTO articles_fts(articles_fts) VALUES ('optimize')")
    conn.execute("INSERT INTO meta VALUES ('synced_at', ?)", (dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),))
    conn.commit()
    conn.execute("VACUUM")
    conn.close()
    return stats


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    only = {x.strip() for x in args.only.split(",") if x.strip()} or None
    t0 = time.time()
    try:
        st = build(args.db, only)
    except Exception as e:                       # noqa: BLE001  (network, adilet, validation)
        print(f"FAILED, the current base is kept: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        sys.exit(1)
    print(json.dumps(st["_check"], ensure_ascii=False))
    print(f"OK: {args.db} replaced in {time.time() - t0:.0f}s", flush=True)
