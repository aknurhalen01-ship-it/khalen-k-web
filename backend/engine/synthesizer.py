"""Extractive synthesis over web sources + «Референт-соавтор» (essays, analyses, manifestos). No LLM, no network.

Three stages for every answer:
  1. candidates — sentences of the fetched pages, BM25 over lemmas against the query (+ a small lead bonus);
  2. meaning   — rubert-tiny2 vectors of the best ≤ 48 candidates: cosine to the query, near-duplicates dropped
                 (cos ≥ 0.90), LexRank centrality (power iteration on the cosine graph);
  3. assembly  — the profile of the request decides the shape:
       howto      «Что понадобится» (lines with quantities) + numbered steps in the order of the best source;
       news       a neutral digest: evaluative / loaded sentences are filtered out, every line cites its source;
       reference  a lead + key points;
       essay      Argumentation Mining: facts with numbers, arguments «за» / «против» by discourse markers ->
                  «Введение -> Тезис -> Антитезис -> Синтез -> Вывод», every borrowed line carries [n];
       manifesto  «Arnur»: short rhythmic theses built from the mined arguments + the house dictionary of rhetorical
                  contrasts; the anti-officialese filter rewrites канцелярит and drops clichés.
Every answer starts with the AI-marking line (Art. 21 of Law No. 230-VIII), added here, never by the content.
Only text that is on the cited pages is quoted; the connective phrases are fixed templates."""
import hashlib
import math
import re

from engine.text import lemmas

MAX_CANDIDATES = 48
DUP_COS = 0.90


def L(lang: str, ru: str, kz: str) -> str:
    return kz if lang == "kz" else ru


MARK = {"ru": "Сформировано автоматически по открытым источникам (Закон РК № 230-VIII). Проверьте факты по ссылкам.",
        "kz": "Ашық дереккөздер бойынша автоматты түрде құрылды (ҚР № 230-VIII Заңы). Деректерді сілтемелер бойынша тексеріңіз."}

# ---------------------------------------------------------------- request profiles
_HOWTO = re.compile(r"рецепт|приготов|испеч|сварит|пожарит|запеч|как (сделать|приготовить|почистить|постирать|вывести|убрать|"
                    r"починить|настроить|посадить|вырастить|сшить)|пошагов|инструкц|своими руками|способ\w* |лайфхак|"
                    r"қалай (жасау|дайындау|пісіру)|рецепті", re.I)
_NEWS = re.compile(r"новост|что (случилось|произошло)|последние (события|данные)|сегодня|вчера|политик|выбор|президент|"
                   r"парламент|мажилис|сенат|правительств|министр|санкци|войн|конфликт|жаңалық|бүгін|сайлау|саясат", re.I)
_ESSAY = re.compile(r"эссе|сочинени|реферат|разбор\w*|аналитическ\w* (статья|записк|обзор)|(напиши|написать|подготовь|составь) "
                    r"(статью|текст|обзор)|аргумент\w* за и против|плюсы и минусы|за и против|pros and cons|essay|эссесі|"
                    r"шығарма", re.I)
_MANIFESTO = re.compile(r"манифест|manifesto|\barnur\b|\bарнур\b|декларац\w* (ценност|принцип)|кредо", re.I)


def profile(query: str) -> str:
    if _MANIFESTO.search(query):
        return "manifesto"
    if _ESSAY.search(query):
        return "essay"
    if _HOWTO.search(query):
        return "howto"
    if _NEWS.search(query):
        return "news"
    return "reference"


# ---------------------------------------------------------------- sentences
_SPLIT = re.compile(r"(?<=[.!?…])\s+(?=[«\"(]?[A-ZА-ЯЁӘІҢҒҮҰҚӨҺ0-9])")
_JUNK = re.compile(r"cookie|подпис(ывайтесь|аться)|реклам|читайте также|поделиться|комментари|©|все права защищены|"
                   r"javascript|авториз|войти|регистрац|источник фото|фото:|видео:|telegram|whatsapp|instagram|"
                   r"\bhttps?://|@\w", re.I)
_UNITS = re.compile(r"\b\d+[.,]?\d*\s*(г|гр|кг|мл|л|ст\.?\s?л|ч\.?\s?л|шт|стакан\w*|щепотк\w*|зубчик\w*|пучок|упаковк\w*|"
                    r"%|минут\w*|мин|час\w*|°c|°|градус\w*)\b|\bпо вкусу\b|\bщепотк", re.I)
_STEP = re.compile(r"^(\d{1,2}[.)]\s|шаг \d|сначала|затем|после (этого|того)|далее|в конце|наконец|добав|нареж|смешай|"
                   r"взбей|разогре|выпека|варит|обжар|залей|посоли|поставь|выложи|перемешай|оставь|снимите|"
                   r"возьмите|промой|очист|нагрей|включи|откройте|нажмите|выберите|положите|налейте)", re.I)


def sentences(doc: dict, di: int) -> list[dict]:
    """[{text, doc, pos, line}] — the page text split into lines, then sentences; junk and fragments dropped."""
    out, pos = [], 0
    for line in (doc.get("text") or "").split("\n"):
        line = " ".join(line.split())
        if not line or line.startswith("=="):          # a section heading of a local article is not a sentence
            continue
        parts = [line] if len(line) < 160 and (_UNITS.search(line) or _STEP.match(line)) else _SPLIT.split(line)
        for s in parts:
            s = s.strip(" -–—•·*")
            short_ok = len(s) >= 6 and len(line) < 80 and _UNITS.search(s)           # an ingredient / quantity line
            if not (25 <= len(s) <= 420 or short_ok) or _JUNK.search(s) or sum(ch.isalpha() for ch in s) < len(s) * 0.4:
                continue
            out.append({"text": s, "doc": di, "pos": pos, "line": len(line) < 160})
            pos += 1
    return out


# ---------------------------------------------------------------- scoring
def bm25(query_terms: list[str], docs_terms: list[list[str]], k1: float = 1.4, b: float = 0.75) -> list[float]:
    n = len(docs_terms) or 1
    avg = sum(len(d) for d in docs_terms) / n or 1.0
    df: dict = {}
    for d in docs_terms:
        for t in set(d):
            df[t] = df.get(t, 0) + 1
    q = set(query_terms)
    out = []
    for d in docs_terms:
        tf: dict = {}
        for t in d:
            if t in q:
                tf[t] = tf.get(t, 0) + 1
        s = 0.0
        for t, f in tf.items():
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * len(d) / avg))
        out.append(s)
    return out


def _vectors(texts: list[str]):
    """rubert-tiny2 vectors (L2-normalised) or None when the model is not installed."""
    try:
        from engine import embedder
        if not embedder.available():
            return None
        return embedder.embed(texts)
    except Exception:  # noqa: BLE001 — the synthesis degrades to lexical scoring, never fails
        return None


def _jaccard_matrix(terms: list[list[str]]):
    sets = [set(t) for t in terms]
    return [[(len(a & b) / len(a | b)) if (a | b) else 0.0 for b in sets] for a in sets]


def lexrank(sim, damping: float = 0.85, iters: int = 30) -> list[float]:
    """Continuous LexRank: PageRank over the non-negative similarity graph (self-loops removed)."""
    n = len(sim)
    if n == 0:
        return []
    w = [[max(0.0, sim[i][j]) if i != j else 0.0 for j in range(n)] for i in range(n)]
    rows = [sum(r) or 1.0 for r in w]
    p = [1.0 / n] * n
    for _ in range(iters):
        p = [(1 - damping) / n + damping * sum(w[j][i] / rows[j] * p[j] for j in range(n)) for i in range(n)]
    m = max(p) or 1.0
    return [x / m for x in p]


def rank(query: str, sents: list[dict]) -> list[dict]:
    """Scores every sentence: 0.40 BM25 + 0.35 cosine to the query + 0.25 LexRank; near-duplicates removed."""
    if not sents:
        return []
    q = lemmas(query)
    terms = [lemmas(s["text"]) for s in sents]
    lex = bm25(q, terms)
    for s, sc, t in zip(sents, lex, terms):
        s["bm25"], s["terms"] = sc + (0.4 if s["pos"] < 3 else 0.0), t
    top = sorted(sents, key=lambda s: -s["bm25"])[:MAX_CANDIDATES]
    vecs = _vectors([query] + [s["text"] for s in top])
    if vecs is not None:
        qv, sv = vecs[0], vecs[1:]
        sim = (sv @ sv.T).tolist()
        cos_q = (sv @ qv).tolist()
    else:
        sim = _jaccard_matrix([s["terms"] for s in top])
        qs = set(q)
        cos_q = [len(qs & set(s["terms"])) / (len(qs) or 1) for s in top]
    lr = lexrank(sim)
    mb = max((s["bm25"] for s in top), default=1.0) or 1.0
    for i, s in enumerate(top):
        s["cos"], s["central"] = cos_q[i], lr[i]
        s["score"] = 0.40 * s["bm25"] / mb + 0.35 * max(0.0, cos_q[i]) + 0.25 * lr[i]
    order = sorted(range(len(top)), key=lambda i: -top[i]["score"])
    kept, kept_idx = [], []
    dup = DUP_COS if vecs is not None else 0.6
    for i in order:
        if any(sim[i][j] >= dup for j in kept_idx):
            continue
        kept_idx.append(i)
        kept.append(top[i])
    return kept


# ---------------------------------------------------------------- style: neutrality, anti-officialese
_LOADED = re.compile(r"позор|предател|шокир|сенсац|скандальн|возмутительн|безумн|кошмар|ужасающ|бред|мракобес|"
                     r"продажн|марионет|режим\w* (кровав|преступн)|враг\w* народ|!{2,}", re.I)
_OFFICIALESE = [
    (r"\bна сегодняшний день\b", "сегодня"), (r"\bв настоящее время\b", "сейчас"), (r"\bв целях\b", "для"),
    (r"\bв рамках\b", "в"), (r"\bданн(ый|ая|ое|ые)\b", "этот"), (r"\bимеет место\b", "есть"),
    (r"\bосуществля(ет|ют)\b", "ведёт"), (r"\bпроизводит(ся)? оплат\w*\b", "платит"),
    (r"\bв связи с тем,? что\b", "потому что"),
]
_BUREAU = re.compile(r"явля(ется|ются)|осуществля|в рамках|данн(ый|ая|ое|ые)|в целях|имеет место", re.I)
_CLICHE = re.compile(r"в современном мире|ни для кого не секрет|играет (важную|ключевую) роль|как известно|"
                     r"не секрет,? что|в наше непростое время|трудно переоценить", re.I)


def plain(text: str) -> str:
    """Канцелярит -> plain words; a cliché opening is cut off the sentence."""
    s = _CLICHE.sub("", text)
    for rx, rep in _OFFICIALESE:
        s = re.sub(rx, rep, s, flags=re.I)
    s = re.sub(r"\s+([,.;:])", r"\1", " ".join(s.split())).strip(" ,;")
    s = re.sub(r"\s—\s—", " —", s)
    return s[:1].upper() + s[1:] if s else s


# ---------------------------------------------------------------- argument mining
_CONTRA = re.compile(r"(?<!\w)(однако|но при этом|тем не менее|вместе с тем|критик\w*|противник\w*|опасени\w*|риск\w*|"
                     r"недостат\w*|минус\w*|угроз\w*|проблем\w*|негативн\w*|вред\w*|снижа\w*|ухудш\w*|сомнени\w*|"
                     r"против\w*|не (позволяет|работает|решает)|бірақ|алайда|қауіп|кемшілі\w*)", re.I)
_PRO = re.compile(r"(?<!\w)(позволя\w*|преимуществ\w*|польз\w*|плюс\w*|способству\w*|помога\w*|улучш\w*|повыша\w*|"
                  r"рост\w*|выгод\w*|эффективн\w*|сторонник\w*|успешн\w*|экономи\w*|возможност\w*|"
                  r"артықшылы\w*|пайда\w*|мүмкіндік\w*)", re.I)
_FACT = re.compile(r"\b\d[\d\s]*[.,]?\d*\s*(%|процент\w*|млн|млрд|тыс\w*|тенге|долл\w*|раз\b|лет\b|год\w*|человек)|"
                   r"\b(19|20)\d\d\b", re.I)


def mine(ranked: list[dict]) -> dict:
    """{"facts", "pro", "contra", "neutral"}: each a list of ranked sentences (best first)."""
    out = {"facts": [], "pro": [], "contra": [], "neutral": []}
    for s in ranked:
        t = s["text"]
        c, p = len(_CONTRA.findall(t)), len(_PRO.findall(t))
        if _FACT.search(t):
            out["facts"].append(s)
        if c > p:
            out["contra"].append(s)
        elif p > c:
            out["pro"].append(s)
        else:
            out["neutral"].append(s)
    return out


# ---------------------------------------------------------------- assembly
def _cite(s: dict) -> str:
    return f"{s['text']} [{s['doc'] + 1}]"


def _sources(docs: list[dict], used: set, lang: str) -> tuple[str, list[dict]]:
    lines, cards = [], []
    for i, d in enumerate(docs):
        if i not in used:
            continue
        lines.append(f"[{i + 1}] {d.get('title') or d.get('site')} — {d.get('url')}")
        cards.append({"type": "source", "n": i + 1, "title": d.get("title") or d.get("site") or "", "site": d.get("site") or "",
                      "url": d.get("url") or "", "ref": f"[{i + 1}] {d.get('site') or ''}"})
    return (L(lang, "Источники:", "Дереккөздер:") + "\n" + "\n".join(lines)) if lines else "", cards


def _howto(query, ranked, docs, lang):
    if not ranked:
        return "", set()
    best_doc = max(range(len(docs)), key=lambda i: sum(s["score"] for s in ranked if s["doc"] == i))
    own = sorted((s for s in ranked if s["doc"] == best_doc), key=lambda s: s["pos"])
    need = [s for s in own if s["line"] and _UNITS.search(s["text"]) and not _STEP.match(s["text"])][:12]
    steps = [s for s in own if s not in need and (_STEP.match(s["text"]) or s["score"] >= 0.35)][:10]
    lead = ranked[0]
    parts = [_cite(lead)]
    if need:
        parts.append(L(lang, "Что понадобится:", "Не қажет:") + "\n" + "\n".join(f"• {s['text']}" for s in need))
    if steps:
        parts.append(L(lang, "Как делать:", "Қалай жасау керек:") + "\n" +
                     "\n".join(f"{i}) {re.sub(r'^\d{1,2}[.)]\s*', '', s['text'])}" for i, s in enumerate(steps, 1)))
    tips = [s for s in ranked if s["doc"] != best_doc and s not in need and s not in steps][:2]
    if tips:
        parts.append(L(lang, "Полезно знать:", "Білген жөн:") + "\n" + "\n".join(f"• {_cite(s)}" for s in tips))
    used = {lead["doc"], best_doc} | {s["doc"] for s in tips}
    return "\n\n".join(parts), used


def _news(query, ranked, docs, lang):
    calm = [s for s in ranked if not _LOADED.search(s["text"])]
    head, more = calm[:3], calm[3:7]
    parts = []
    if head:
        parts.append(L(lang, "Коротко:", "Қысқаша:") + "\n" + "\n".join(f"• {_cite(s)}" for s in head))
    if more:
        parts.append(L(lang, "Подробнее:", "Толығырақ:") + "\n" + "\n".join(f"• {_cite(s)}" for s in more))
    parts.append(L(lang, "Сводка нейтральная: только сообщения источников, без оценок. Сверьте дату публикации по ссылкам.",
                   "Шолу бейтарап: тек дереккөздердің хабарлары, бағасыз. Жариялану күнін сілтемелерден тексеріңіз."))
    return "\n\n".join(parts), {s["doc"] for s in head + more}


def _reference(query, ranked, docs, lang):
    if not ranked:
        return "", set()
    lead, points = ranked[0], ranked[1:6]
    parts = [_cite(lead)]
    if points:
        parts.append(L(lang, "Главное:", "Негізгісі:") + "\n" + "\n".join(f"• {_cite(s)}" for s in points))
    return "\n\n".join(parts), {s["doc"] for s in [lead] + points}


def _topic(query: str) -> str:
    q = re.sub(r"^(напиши|написать|подготовь|составь|сделай|нужно|нужен|нужна|помоги)\s+", "", query.strip(), flags=re.I)
    q = re.sub(r"^(мне\s+)?(эссе|манифест|разбор|статью|обзор|реферат|сочинение)\s+(о|об|про|на тему|по теме)?\s*", "", q, flags=re.I)
    return q.strip(" .?!«»\"") or query.strip()


def _essay(query, ranked, docs, lang):
    m = mine(ranked)
    topic = _topic(query)
    used: set = set()

    def take(items, n):
        out = [s for s in items if s["text"] not in taken][:n]
        for s in out:
            taken.add(s["text"])
            used.add(s["doc"])
        return out

    taken: set = set()
    intro = take(sorted(ranked, key=lambda s: -s.get("central", 0)), 1)
    pro, contra, facts = take(m["pro"], 3), take(m["contra"], 3), take(m["facts"], 3)
    bridge = take(m["neutral"], 2)
    parts = [L(lang, f"«{topic}»: разбор по открытым источникам", f"«{topic}»: ашық дереккөздер бойынша талдау")]
    parts.append(L(lang, "Введение", "Кіріспе") + "\n" + L(lang, f"Тема «{topic}» вызывает споры, и поэтому её стоит разобрать по фактам, а не по эмоциям. ",
                                                         f"«{topic}» тақырыбы даулы, сондықтан оны эмоциямен емес, деректермен талдаған жөн. ")
                 + (" ".join(_cite(s) for s in intro)))
    if pro or facts:
        parts.append(L(lang, "Тезис", "Тезис") + "\n" + "\n".join(f"• {plain(_cite(s))}" for s in pro + facts[:1]))
    if contra:
        parts.append(L(lang, "Антитезис", "Антитезис") + "\n" + "\n".join(f"• {plain(_cite(s))}" for s in contra))
    syn = bridge + facts[1:]
    parts.append(L(lang, "Синтез", "Синтез") + "\n" + L(lang, "Обе стороны опираются на реальные данные, поэтому вопрос не в том, «да» или «нет», "
                                                     "а в условиях, при которых польза перевешивает риски.",
                                                     "Екі тарап та нақты деректерге сүйенеді, сондықтан мәселе «иә» не «жоқ» емес, "
                                                     "пайда тәуекелден басым болатын жағдайларда.")
                 + ("\n" + "\n".join(f"• {plain(_cite(s))}" for s in syn) if syn else ""))
    parts.append(L(lang, "Вывод", "Қорытынды") + "\n" + L(
        lang, f"Взвешенная позиция по теме «{topic}»: опираться на проверяемые цифры, учитывать аргументы противников и "
              "решать по результату, а не по лозунгу. Проверьте каждую цитату по ссылке — это каркас для вашего текста, а не готовая истина.",
        f"«{topic}» бойынша салмақты ұстаным: тексерілетін сандарға сүйену, қарсыластардың дәлелдерін ескеру және ұранға емес, "
        "нәтижеге қарап шешу. Әр дәйексөзді сілтеме бойынша тексеріңіз — бұл сіздің мәтініңіздің қаңқасы ғана."))
    return "\n\n".join(parts), used


# the house dictionary of rhetorical contrasts («Arnur»): short, concrete, no officialese
CONTRASTS = {
    "ru": ["Не обещания — а поступки.", "Не страх — а знание.", "Не шум — а смысл.", "Не «когда-нибудь» — а сегодня.",
           "Не громкие слова — а честные цифры.", "Не ждать разрешения — а брать ответственность.",
           "Не против кого-то — а ради общего дела.", "Не идеальный план — а первый шаг."],
    "kz": ["Уәде емес — іс.", "Қорқыныш емес — білім.", "Шу емес — мағына.", "«Бір күні» емес — бүгін.",
           "Қатты сөз емес — адал сан.", "Рұқсат күту емес — жауапкершілік алу.",
           "Біреуге қарсы емес — ортақ іс үшін.", "Мінсіз жоспар емес — алғашқы қадам."],
}


def _short(text: str, limit: int = 140) -> str:
    """A rhythmic line: the first clause that carries meaning, ≤ limit chars."""
    s = plain(re.sub(r"\s*\[[0-9]+\]$", "", text))
    if len(s) > limit:
        cut = max(s.rfind(", ", 0, limit), s.rfind(" — ", 0, limit), s.rfind("; ", 0, limit))
        s = s[:cut] if cut > 50 else s[:limit].rsplit(" ", 1)[0]
    return s.rstrip(" ,;:—") + "."


def _manifesto(query, ranked, docs, lang):
    m = mine(ranked)
    topic = _topic(query)
    seed = int(hashlib.sha256(topic.lower().encode()).hexdigest(), 16)
    pool = CONTRASTS["kz" if lang == "kz" else "ru"]
    contrasts = [pool[(seed + i * 3) % len(pool)] for i in range(4)]
    clean = [s for s in ranked if not _BUREAU.search(plain(s["text"]))]       # officialese that plain() cannot fix
    m = mine(clean)
    picked = list({s["text"]: s for s in m["pro"][:3] + m["facts"][:2] + m["neutral"][:2]}.values())[:5]
    used = {s["doc"] for s in picked}
    lines = [L(lang, f"МАНИФЕСТ: {topic.upper()}", f"МАНИФЕСТ: {topic.upper()}"), "",
             L(lang, "Мы говорим прямо.", "Біз тура айтамыз."), contrasts[0], ""]
    for i, s in enumerate(picked, 1):
        lines.append(f"{i}. {_short(s['text'])} [{s['doc'] + 1}]")
        if i in (2, 4) and len(contrasts) > i // 2:
            lines += ["", contrasts[i // 2], ""]
    risks = m["contra"][:2]
    if risks:
        lines += ["", L(lang, "Мы видим риски — и называем их:", "Біз тәуекелді көреміз және оны атаймыз:")]
        lines += [f"— {_short(s['text'])} [{s['doc'] + 1}]" for s in risks]
        used |= {s["doc"] for s in risks}
    lines += ["", contrasts[3], L(lang, "Начинаем с себя. Начинаем сегодня.", "Өзімізден бастаймыз. Бүгін бастаймыз.")]
    return "\n".join(lines).replace("\n\n\n", "\n\n"), used


BUILDERS = {"howto": _howto, "news": _news, "reference": _reference, "essay": _essay, "manifesto": _manifesto}


def synthesize(query: str, docs: list[dict], lang: str = "ru", kind: str | None = None) -> dict:
    """{"kind", "text" (marked, with sources), "sources": [source cards], "body"} — empty body when nothing usable."""
    kind = kind or profile(query)
    sents = [s for i, d in enumerate(docs) for s in sentences(d, i)]
    ranked = rank(query, sents)
    body, used = BUILDERS[kind](query, ranked, docs, lang)
    src_text, cards = _sources(docs, used, lang)
    mark = MARK["kz" if lang == "kz" else "ru"]
    text = "\n\n".join(p for p in (mark, body, src_text) if p)
    return {"kind": kind, "text": text, "body": body, "sources": cards, "sentences": len(sents)}


# ================================================================ V3.0: the living voice of Khalen AI
# The facts are still only sentences of the cited sources ([n]); what changes is the dramaturgy around them:
#   explain   — the essence first, then 2–3 facets with short bridging beats, a short closing line from the sources;
#   dialectic — «Суть» (the strongest thesis) -> «Контраст» (where it breaks: contra-marked sentences) ->
#               «Синтез и вывод» (a persona_core thesis of Khalen AI + a practical sentence);
#   follow-ups on the same thread — why (causal sentences), example, deeper (unused sections), simpler, practice,
#               contrast / reverse, link (sentences that hold both ideas).
# Bridging beats are fixed templates (never facts), chosen deterministically by the query so the rhythm varies.
_BANNED = re.compile(r"как (искусственный интеллект|ии|языковая модель|нейросеть)[, ]+я|я всего лишь (программа|модель|ии)|"
                     r"как языковая модель", re.I)
_CAUSE = re.compile(r"(?<!\w)(потому что|поскольку|так как|из-за|благодаря|в результате|вследствие|причин\w*|поэтому|"
                    r"объясня\w*|обусловлен\w*|приводит к|вызыва\w*|основан\w* на|за счёт|за счет)(?!\w)", re.I)
_EXAMPLE = re.compile(r"(?<!\w)(например|к примеру|в частности|так,|скажем|таких как|такие как|в том числе|мысалы)(?!\w)", re.I)
_PRACT = re.compile(r"(?<!\w)(применя\w*|использу\w*|на практике|позволя\w*|служ\w*|в быту|в промышленности|в технике|"
                    r"в повседневной|помога\w*|работа\w*|устанавлива\w*|қолданыл\w*)(?!\w)", re.I)
_DEF = re.compile(r"\s(—|–|-|это|является|называют|называется)\s", re.I)

BEATS = {
    "ru": {"facet": ["И ещё одна грань.", "Теперь глубже.", "Важная деталь.", "Дальше — механика.", "Посмотрим шире."],
           "short": ["Коротко:", "Если сжать до одной строки:", "Суть в одной фразе:"],
           "essence": "Суть.", "contrast": "Контраст.", "synth": "Синтез и вывод.",
           "no_contra": "Серьёзного возражения в моей базе нет — значит, тезис держится, но проверять его стоит на практике.",
           "persona": "С позиции Khalen AI:", "why": "Причина — вот в чём.", "example": "Пример из источников.",
           "deeper": "Копнём глубже.", "simpler": "Проще говоря.", "practice": "Теперь — практика.",
           "reverse": "А теперь наоборот — где это не работает.", "link": "Связь здесь такая.",
           "meaning": "Смысл — не в определении, а в следствиях."},
    "kz": {"facet": ["Тағы бір қыры.", "Енді тереңірек.", "Маңызды деталь.", "Әрі қарай — механика.", "Кеңірек қарайық."],
           "short": ["Қысқаша:", "Бір жолға сыйғызсақ:", "Бір сөйлеммен:"],
           "essence": "Мәні.", "contrast": "Қарама-қайшылық.", "synth": "Синтез және қорытынды.",
           "no_contra": "Менің базамда елеулі қарсы дәлел жоқ — тезис тұр, бірақ оны тәжірибеде тексерген жөн.",
           "persona": "Khalen AI ұстанымы:", "why": "Себебі мынада.", "example": "Дереккөздерден мысал.",
           "deeper": "Тереңірек қарайық.", "simpler": "Қарапайым тілмен.", "practice": "Енді — тәжірибе.",
           "reverse": "Ал енді керісінше — бұл қай жерде жұмыс істемейді.", "link": "Байланыс мынадай.",
           "meaning": "Мағына анықтамада емес, салдарында."},
}
TONE_OPEN = {
    "ru": {"tired": "Коротко, без лишнего.", "skeptic": "Сомнение — правильный инструмент. Вот что говорят факты.",
           "irony": "Иронию оценил. А по существу — так.", "excited": "Хорошая тема — разберём по-настоящему."},
    "kz": {"tired": "Қысқа, артығы жоқ.", "skeptic": "Күмән — дұрыс құрал. Деректер мынаны айтады.",
           "irony": "Әзіліңізді түсіндім. Ал мәні бойынша — былай.", "excited": "Жақсы тақырып — шынымен талдайық."},
}
MARK_REFLECT = {"ru": "Сформировано ИИ Khalen AI (Закон РК № 230-VIII): это рассуждение, а не подтверждённый источником факт.",
                "kz": "Khalen AI ЖИ құрастырды (ҚР № 230-VIII Заңы): бұл дереккөзбен расталған факт емес, пайымдау."}


_WEAK = {"мочь", "быть", "это", "который", "весь", "такой", "свой", "тут", "здесь", "причём"}


def skey(text: str) -> str:
    return hashlib.blake2s(text.encode(), digest_size=4).hexdigest()


def _pick(seed: str, pool: list, i: int = 0):
    return pool[(int(hashlib.sha256(seed.encode()).hexdigest(), 16) + i) % len(pool)]


def _ok(s: dict, used: set) -> bool:
    return skey(s["text"]) not in used and not _BANNED.search(s["text"]) and not _BUREAU.search(s["text"])


def compose(query: str, docs: list[dict], lang: str = "ru", mode: str = "explain", tone: str | None = None,
            persona: list[dict] | None = None, used: set | None = None, anchor: str = "", extra: str = "") -> dict:
    """{"text" (marked, with sources), "body", "sources", "used" (sentence keys), "mode"} — empty body when the sources
    have nothing for this mode (the caller then reflects honestly instead of inventing)."""
    lg = "kz" if lang == "kz" else "ru"
    B = BEATS[lg]
    used = set(used or ())
    persona = persona or []
    all_docs = docs + persona
    sents = [s for i, d in enumerate(all_docs) for s in sentences(d, i)]
    fact_sents = [s for s in sents if s["doc"] < len(docs)]
    pers_sents = [s for s in sents if s["doc"] >= len(docs) and _ok(s, used)]
    q = " ".join(x for x in (query, anchor, extra) if x)
    ranked = [s for s in rank(q, fact_sents) if _ok(s, used)]
    taken: list = []

    def take(cands, n=1):
        out = []
        for s in cands:
            if len(out) >= n:
                break
            if s not in taken and all(s["text"] != t["text"] for t in taken):
                out.append(s)
                taken.append(s)
        return out

    parts: list[str] = []
    if tone in TONE_OPEN[lg] and mode in ("explain", "dialectic"):
        parts.append(TONE_OPEN[lg][tone])
    brief = tone == "tired"
    if mode == "explain" or mode == "simpler":
        lead_pool = sorted([s for s in ranked if s["doc"] == 0 and s["pos"] < 4 and _DEF.search(s["text"])],
                           key=lambda s: s["pos"]) or ranked
        if mode == "simpler":
            lead_pool = sorted(lead_pool[:6], key=lambda s: len(s["text"]))
            parts.append(B["simpler"])
        lead = take(lead_pool)
        if not lead:
            return {"text": "", "body": "", "sources": [], "used": [], "mode": mode}
        parts.append(_cite(lead[0]))
        if mode == "explain" and not brief:
            facets = take([s for s in ranked if s is not lead[0]], 3)
            for i, s in enumerate(facets):
                if i in (0, 2) and len(facets) > 1:
                    parts.append(_pick(query, B["facet"], i))
                parts.append(_cite(s))
            short = [s for s in ranked[:12] if s not in taken and 30 <= len(s["text"]) <= 120]
            if short:
                parts.append(f"{_pick(query, B['short'])} {_cite(take(short)[0])}")
    elif mode in ("dialectic", "meaning", "reverse"):
        m = mine(ranked)
        lead_doc = ranked[0]["doc"] if ranked else 0
        if mode == "reverse":
            thesis, contra = [], take(m["contra"], 2)
            if not contra:
                return {"text": "", "body": "", "sources": [], "used": [], "mode": mode}
        else:
            thesis = take([s for s in ranked if s not in m["contra"] and s["doc"] == lead_doc], 1 if brief else 2)
            if not thesis and not (mode == "meaning" and pers_sents):     # «смысл» may rest on the persona alone
                return {"text": "", "body": "", "sources": [], "used": [], "mode": mode}
            contra = take(m["contra"], 1)            # one stays in reserve for «А если наоборот?»
        if mode == "meaning":
            parts += [B["meaning"]] + [_cite(x) for x in thesis]
        elif mode == "reverse":
            parts += [B["reverse"]] + ([_cite(s) for s in contra] or [B["no_contra"]])
        if mode == "dialectic":
            parts.append(f"{B['essence']} " + " ".join(_cite(s) for s in thesis))
            parts.append(f"{B['contrast']} " + (" ".join(_cite(s) for s in contra) if contra else B["no_contra"]))
        syn = []
        if pers_sents:
            pr = rank(q, pers_sents)
            best = sorted(pr, key=lambda s: -s.get("cos", 0))[:1]           # the closest thesis by meaning
            if best:
                taken.append(best[0])
                syn.append(f"{B['persona']} {_cite(best[0])}")
        prac = take([s for s in ranked if _PRACT.search(s["text"])], 1) if mode != "reverse" else []
        syn += [_cite(s) for s in prac]
        if syn:
            parts.append(f"{B['synth']} " + " ".join(syn))
    else:
        rx = {"why": _CAUSE, "example": _EXAMPLE, "practice": _PRACT}.get(mode)
        if rx is not None:
            pool = [s for s in ranked if rx.search(s["text"])]
        elif mode == "link":
            terms = [set(lemmas(anchor)) - _WEAK, set(lemmas(extra)) - _WEAK]
            pool = [s for s in ranked if all(t & set(s.get("terms") or lemmas(s["text"])) for t in terms if t)]
        else:                                     # deeper: the best unused sentences, later sections welcome
            pool = sorted(ranked[:14], key=lambda s: -s["pos"] * 0.01 - s["score"])
        got = take(pool, 2 if mode != "deeper" else 3)
        if not got:
            return {"text": "", "body": "", "sources": [], "used": [], "mode": mode}
        parts.append(B.get(mode, ""))
        parts += [_cite(s) for s in got]
        if mode == "link" and pers_sents:
            pr = sorted(rank(q, pers_sents), key=lambda s: -s.get("cos", 0))[:1]
            if pr:
                taken.append(pr[0])
                parts.append(f"{B['persona']} {_cite(pr[0])}")
    body = "\n\n".join(plain(p) if p.endswith("]") else p for p in parts if p)
    src_text, cards = _sources(all_docs, {s["doc"] for s in taken}, lang)
    text = "\n\n".join(x for x in (MARK[lg], body, src_text) if x)
    return {"text": text, "body": body, "sources": cards, "used": [skey(s["text"]) for s in taken], "mode": mode}


SOCRATIC = {
    "why": ("Почему это так?", "Неге олай?"), "contrast": ("В чём здесь главное противоречие?", "Мұндағы басты қайшылық неде?"),
    "practice": ("Разобрать с точки зрения практики", "Тәжірибе тұрғысынан талдау"), "example": ("Приведи пример", "Мысал келтір"),
    "deeper": ("Раскрой глубже", "Тереңірек аш"), "simpler": ("Объясни проще", "Қарапайым түсіндір"),
    "link": ("Связать с физическим ИИ", "Физикалық ЖИ-мен байланыстыру"), "meaning": ("А в чём тогда смысл?", "Онда мәні неде?"),
    "reverse": ("А если наоборот?", "Ал керісінше болса?"),
}
_NEXT = {"explain": ["why", "contrast", "example", "deeper"], "simpler": ["why", "example", "deeper"],
         "dialectic": ["practice", "reverse", "link", "meaning"], "meaning": ["practice", "reverse", "why"],
         "reverse": ["meaning", "practice", "why"], "why": ["example", "contrast", "deeper"],
         "example": ["why", "practice", "deeper"], "deeper": ["why", "contrast", "practice"],
         "practice": ["contrast", "link", "example"], "link": ["meaning", "practice", "contrast"]}


def socratic(mode: str, lang: str, last: list | None = None, n: int = 3) -> list[str]:
    """Chips that continue the thought: Socratic questions / a change of angle, never the same as the last turn."""
    i = 1 if lang == "kz" else 0
    out = [SOCRATIC[k][i] for k in _NEXT.get(mode, _NEXT["explain"]) if SOCRATIC[k][i] not in (last or [])]
    return out[:n]
