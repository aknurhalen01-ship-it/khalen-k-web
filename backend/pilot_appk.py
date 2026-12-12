"""Step-by-step APPK check (sub-mode of the /pilot-agent «Legal SOS»): no LLM, no external API, stdlib only.

Pieces:
* a tiny RU/KZ text pipeline (tokens, stop words, a crude suffix stemmer);
* BM25 over the article reference (appk_articles.json) and TF-IDF cosine between the demands of the
  application and the paragraphs of the authority's answer (ignored arguments, art. 79-80);
* procedural detectors: working-day deadline (art. 76), refusal without a hearing (art. 73),
  an «information letter» instead of an administrative act (art. 4, 78, 80, 91), no appeal
  procedure in the answer (art. 80 p. 5, 92 p. 1-1), formal demands (art. 14-15);
* a proactive dialogue state machine that asks for the missing facts one at a time;
* a Clause Graph: violation nodes -> remedy nodes -> the document form (complaint / lawsuit),
  combined into a structured draft with adilet.zan.kz links.

The state is a plain JSON-able dict; crypto_state.py encrypts it. Every user text reaching this
module has already been passed through pii.scrub_pii by the router.
"""
import calendar
import datetime as dt
import json
import math
import os
import re
import time
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ARTICLES_PATHS = [os.environ.get("PILOT_ARTICLES", ""), "/opt/khalen-k/data/appk_articles.json",
                  os.path.join(HERE, "appk_articles.json")]
KZ_TZ = dt.timezone(dt.timedelta(hours=5))
MAX_HISTORY = 400
TERM_DAYS = 15            # art. 76 p. 1
COMPLAINT_DAYS = 20       # art. 99


def L(lang, ru, kz):
    return kz if lang == "kz" else ru


# ---------------------------------------------------------------- text pipeline
_WORD = re.compile(r"[a-zа-яёәғқңөұүһі0-9]+")
_STOP = set("""и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было
вот от меня еще нет о из ему когда даже ну ли если уже или ни быть был него до вас вам ведь там потом себя
ничего ей может они тут где есть надо ней для мы тебя их чем была сам чтобы без чего раз тоже себе под будет
тогда кто этот того потому этого какой совсем ним здесь этом один мой тем нее сейчас были куда всех можно при
об другой после над больше тот через эти нас про всего них какая много эту моя свою этой перед им более всегда
между прошу просим ваш вашего вашей уважаемый уважаемая сообщаем также данный данной указанный который которая
которые является года год г ст статьи статья пункт п ч рк республики казахстан
және мен бен пен де та те бұл осы сол ол біз сіз үшін туралы бойынша жөнінде немесе бірақ сондықтан егер еді
деп қана ғана әр барлық сұраймын сізге сіздің жылғы""".split())
_SUFFIXES = sorted("""иями ями ами ого его ому ему ыми ими ешь ете ить ать ять еть ует уют ость ости ние ния нию нии
ием ией ах ях ов ев ей ой ий ый ая яя ое ее ую юю ом ем ам ям их ых ия ие ию ии а я о е ы и у ю ь
лары лері дары дері тары тері лар лер дар дер тар тер ның нің дың дің тың тің ған ген қан кен ға ге қа ке
нан нен дан ден тан тен ды ді ты ті ны ні ын ін сы сі""".split(), key=len, reverse=True)


def norm_text(text: str) -> str:
    return (text or "").lower().replace("ё", "е")


def stem(w: str) -> str:
    if len(w) <= 4 or w.isdigit():
        return w
    for _ in range(2):
        for s in _SUFFIXES:
            if w.endswith(s) and len(w) - len(s) >= 4:
                w = w[:-len(s)]
                break
        else:
            break
    return w[:7]


def tokens(text: str) -> list[str]:
    return [stem(w) for w in _WORD.findall(norm_text(text)) if w not in _STOP and len(w) > 1]


class BM25:
    def __init__(self, docs: list[list[str]], k1=1.5, b=0.75):
        self.docs, self.k1, self.b = docs, k1, b
        self.tf = [Counter(d) for d in docs]
        self.avg = (sum(len(d) for d in docs) / len(docs)) if docs else 1.0
        df = Counter(t for d in docs for t in set(d))
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for tf, d in zip(self.tf, self.docs):
            s, dl = 0.0, len(d) or 1
            for t in set(query):
                f = tf.get(t)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / self.avg))
            out.append(s)
        return out


def tfidf_vectors(docs: list[list[str]]) -> list[dict]:
    n = len(docs)
    df = Counter(t for d in docs for t in set(d))
    vecs = []
    for d in docs:
        tf = Counter(d)
        v = {t: (1 + math.log(c)) * (math.log((n + 1) / (df[t] + 1)) + 1) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({t: x / norm for t, x in v.items()})
    return vecs


def cosine(a: dict, b: dict) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(t, 0.0) for t, x in a.items())


# ---------------------------------------------------------------- article reference
_ART = None


def articles() -> dict:
    global _ART
    if _ART is None:
        for p in ARTICLES_PATHS:
            if p and os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    data = json.load(f)
                break
        else:
            raise RuntimeError("appk_articles.json not found")
        arts = {a["num"]: a for a in data["articles"]}
        nums = list(arts)
        docs = [tokens(" ".join([a["title_ru"], a["title_kz"], a["summary_ru"], a["summary_kz"],
                                 " ".join(a["triggers"]) * 2])) for a in arts.values()]
        _ART = {"by_num": arts, "nums": nums, "bm25": BM25(docs), "url_ru": data["url_ru"], "url_kz": data["url_kz"],
                "triggers": [(n, [norm_text(t) for t in arts[n]["triggers"]]) for n in nums]}
    return _ART


def adilet(lang: str) -> str:
    a = articles()
    return a["url_kz"] if lang == "kz" else a["url_ru"]


def search_articles(text: str, k: int = 4) -> list[int]:
    a = articles()
    q = tokens(text)
    sc = a["bm25"].scores(q) if q else [0.0] * len(a["nums"])
    low = norm_text(text)
    for i, (n, trig) in enumerate(a["triggers"]):          # exact trigger phrases add a bonus
        sc[i] += sum(1.5 for t in trig if t in low)
    ranked = sorted(range(len(sc)), key=lambda i: -sc[i])
    return [a["nums"][i] for i in ranked[:k] if sc[i] > 0.5]


def norm_card(num: int, lang: str) -> dict:
    art = articles()["by_num"][num]
    return {"type": "norm", "num": num, "title": art["title_kz" if lang == "kz" else "title_ru"],
            "summary": art["summary_kz" if lang == "kz" else "summary_ru"], "url": adilet(lang)}


# ---------------------------------------------------------------- dates and working days
_RU_M = {"янв": 1, "фев": 2, "мар": 3, "апр": 4, "мая": 5, "май": 5, "июн": 6, "июл": 7, "авг": 8, "сен": 9,
         "окт": 10, "ноя": 11, "дек": 12}
_KZ_M = {"қаңтар": 1, "ақпан": 2, "наурыз": 3, "сәуір": 4, "мамыр": 5, "маусым": 6, "шілде": 7, "тамыз": 8,
         "қыркүйек": 9, "қазан": 10, "қараша": 11, "желтоқсан": 12}
_RX_NUM = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?!\d)")
_RX_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_RX_RU = re.compile(r"(?<!\d)(\d{1,2})\s+(январ[ья]|феврал[ья]|марта?|апрел[ья]|ма[йя]|июн[ья]|июл[ья]|августа?|"
                    r"сентябр[ья]|октябр[ья]|ноябр[ья]|декабр[ья])\s+(\d{4})")
_KZM = "|".join(_KZ_M)
_RX_KZ1 = re.compile(r"(\d{4})\s*(?:ж\.|жылғы|жыл)?\s*(\d{1,2})\s*-?\s*(" + _KZM + r")")
_RX_KZ2 = re.compile(r"(?<!\d)(\d{1,2})\s+(" + _KZM + r")\w*\s+(\d{4})")


def today() -> dt.date:
    return dt.datetime.now(KZ_TZ).date()


def _mk(y, m, d):
    y = int(y)
    if y < 100:
        y += 2000
    try:
        x = dt.date(y, int(m), int(d))
    except ValueError:
        return None
    return x if 2015 <= x.year <= today().year + 1 else None


def find_dates(text: str) -> list[dt.date]:
    low = norm_text(text)
    found = []
    for rx, conv in ((_RX_ISO, lambda g: _mk(g[0], g[1], g[2])),
                     (_RX_NUM, lambda g: _mk(g[2], g[1], g[0])),
                     (_RX_RU, lambda g: _mk(g[2], _RU_M[g[1][:3]], g[0])),
                     (_RX_KZ1, lambda g: _mk(g[0], _KZ_M[g[2]], g[1])),
                     (_RX_KZ2, lambda g: _mk(g[2], _KZ_M[g[1]], g[0]))):
        for m in rx.finditer(low):
            d = conv(m.groups())
            if d:
                found.append((m.start(), d))
    if not found:
        if re.search(r"\b(сегодня|бүгін)\b", low):
            found.append((0, today()))
        elif re.search(r"\b(вчера|кеше)\b", low):
            found.append((0, today() - dt.timedelta(days=1)))
    return [d for _, d in sorted(found)]


_FIXED_HOLIDAYS = [(1, 1), (1, 2), (1, 7), (3, 8), (3, 21), (3, 22), (3, 23), (5, 1), (5, 7), (5, 9), (7, 6),
                   (8, 30), (10, 25), (12, 16)]
_HOL_CACHE: dict = {}


def holidays(year: int) -> set:
    """Fixed public holidays of the RK; one falling on a weekend moves the day off to the next working
    day (Labour Code). Kurban ait (moving date) and one-off government transfers are NOT included."""
    if year not in _HOL_CACHE:
        days = {dt.date(year, m, d) for m, d in _FIXED_HOLIDAYS if (m, d) != (1, 7)}
        out = set(days) | {dt.date(year, 1, 7)}
        for h in sorted(days):
            if h.weekday() >= 5:
                x = h + dt.timedelta(days=1)
                while x.weekday() >= 5 or x in out:
                    x += dt.timedelta(days=1)
                out.add(x)
        _HOL_CACHE[year] = out
    return _HOL_CACHE[year]


def is_workday(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in holidays(d.year)


def add_workdays(start: dt.date, n: int) -> dt.date:
    d, c = start, 0
    while c < n:
        d += dt.timedelta(days=1)
        if is_workday(d):
            c += 1
    return d


def workdays_between(a: dt.date, b: dt.date) -> int:
    """Working days in (a, b]."""
    c, d = 0, a
    while d < b:
        d += dt.timedelta(days=1)
        c += is_workday(d)
    return c


def add_months(d: dt.date, n: int) -> dt.date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def fmt(d) -> str:
    if isinstance(d, str):
        d = dt.date.fromisoformat(d)
    return d.strftime("%d.%m.%Y")


# ---------------------------------------------------------------- detectors
RX = {k: re.compile(v, re.I) for k, v in {
    "refusal": r"отказ|отклон|без удовлетворен|не представляется возможн|не подлежит удовлетвор|не может быть удовлетвор|"
               r"оснований для .{0,40}нет|отсутствуют основания|бас тарт|қанағаттандырусыз|мүмкін емес|негіз жоқ",
    "letter": r"информационн|разъясняем|сообщаем|доводим до (вашего )?сведения|на ваше обращение|в ответ на ваше|"
              r"хабарлаймыз|түсіндіреміз|мәлімдейміз",
    "act": r"\bрешени[ея]\b|\bприказ|постановлени|административн\w* акт|\bшешім|\bбұйрық|қаулы|әкімшілік акт",
    "appeal": r"обжалова|порядке, установленном .{0,40}(жалоб|обжал)|вышестоящ|в суд|шағым жас|шағымдан|сотқа",
    "hearing": r"заслушив|предварительн\w* решени|выразить (свою )?позицию|тыңда|алдын ала шешім",
    "extension": r"продл|ұзарт",
    "formal": r"не представлен|не предоставлен|отсутству\w* (необходим\w* )?документ|не соответству\w* (форм|требован)|"
              r"не приложен|не полный пакет|неполн\w* пакет|құжат\w* (жоқ|ұсынылмаған)",
    "citation": r"\bст\.|стать[яеи]|\bп\.\s*\d|\bпп\.|подпункт|пункт|\d+-бап|\bбап",
    "redirect": r"перенаправ|не входит в (нашу )?компетенц|не относится к компетенц|құзырет\w* жатпайды|әрі қарай жолда",
    "request": r"\b(прошу|просим|требую|требуем|обязать|предоставить|выдать|рассмотреть|отменить|разъяснить|провести|"
               r"принять меры|устранить|признать|сұраймын|сұраймыз|талап етемін|беруді|қарауды|жоюды|міндеттеуді)",
}.items()}
_YES = re.compile(r"^\s*(да|ага|было|были|уведомляли|заслушивали|иә|ия|йә|болды|yes)\b", re.I)
_NO = re.compile(r"^\s*(нет|не было|не уведомляли|не заслушивали|никто|жоқ|болған жоқ|болмады|no)\b", re.I)
_UNKNOWN = re.compile(r"не помню|не знаю|не уверен|пропуст|дальше|білмеймін|есімде жоқ|өткіз|skip", re.I)
_RESTART = re.compile(r"^\s*(заново|сначала|новое дело|начать заново|басынан|жаңа іс|қайта бастау)\s*[.!]?\s*$", re.I)
_NO_ANSWER = re.compile(r"нет ответа|ответа нет|не ответили|ответ не (получ|пришел|пришёл)|не получил|без ответа|"
                        r"жауап жоқ|жауап бермеді|жауап келмеді", re.I)
_LETTER_ANS = re.compile(r"письм|хат|сообщаем|разъясн", re.I)
_ACT_ANS = re.compile(r"решени|приказ|постановл|акт|шешім|бұйрық|қаулы", re.I)
_KIND_C = re.compile(r"жалоб|шағым|досудеб|вышестоящ", re.I)
_KIND_L = re.compile(r"\bиск|\bсуд|талап|\bсот", re.I)
_DRAFT = re.compile(r"^\s*(черновик|проект|документ|draft|жоба|құжат)\s*[.!]?\s*$", re.I)


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?;])\s+|\n+", text or "")
    return [" ".join(p.split()) for p in parts if len(p.strip()) > 3]


def split_paragraphs(text: str) -> list[str]:
    paras = [" ".join(p.split()) for p in re.split(r"\n\s*\n|\n(?=\s*\d+[.)]\s)", text or "") if p.strip()]
    if len(paras) <= 2:                       # one block: windows of two sentences
        s = split_sentences(text)
        paras = [" ".join(s[i:i + 2]) for i in range(0, len(s), 2)] or paras
    return [p for p in paras if len(p) > 15]


def extract_demands(application: str) -> list[str]:
    sents = split_sentences(application)
    out, after_request = [], False
    for s in sents:
        if RX["request"].search(s):
            out.append(s)
            after_request = s.rstrip().endswith(":")
        elif after_request and re.match(r"^\s*(\d+[.)]|[-–•])\s*", s):
            out.append(s)
        else:
            after_request = False
    if not out:                               # no explicit «прошу»: the longest arguments
        out = sorted((s for s in sents if len(s) >= 40), key=len, reverse=True)[:5]
    seen, res = set(), []
    for s in out:
        k = s.lower()[:120]
        if k not in seen and len(tokens(s)) >= 2:
            seen.add(k)
            res.append(s[:600])
    return res[:10]


def check_demands(application: str, answer: str) -> list[dict]:
    demands = extract_demands(application)
    paras = split_paragraphs(answer)
    if not demands or not paras:
        return []
    toks = [tokens(x) for x in demands + paras]
    vecs = tfidf_vectors(toks)
    bm = BM25(toks[len(demands):])
    res = []
    for i, d in enumerate(demands):
        cos = [cosine(vecs[i], vecs[len(demands) + j]) for j in range(len(paras))]
        bms = bm.scores(toks[i])
        top = max(bms) or 1.0
        comb = [0.7 * c + 0.3 * (b / top) * min(1.0, top / 4) for c, b in zip(cos, bms)]
        j = max(range(len(paras)), key=lambda k: comb[k])
        s = comb[j]
        status = "ok" if s >= 0.22 else ("partial" if s >= 0.11 else "ignored")
        res.append({"req": d, "status": status, "score": round(s, 3), "match": paras[j][:240] if s >= 0.11 else ""})
    return res


def answer_signals(answer: str) -> dict:
    a = answer or ""
    sig = {k: bool(RX[k].search(a)) for k in ("refusal", "letter", "act", "appeal", "hearing", "extension", "formal",
                                               "citation", "redirect")}
    sig["short"] = len(a) < 450
    if sig["refusal"] and sig["letter"] and not sig["act"]:
        sig["form"] = "letter"
    elif sig["act"] and not sig["letter"]:
        sig["form"] = "act"
    else:
        sig["form"] = None
    return sig


# ---------------------------------------------------------------- analysis
V = {   # violation nodes: (title ru, title kz, articles, severity)
    "silence": ("Бездействие: ответ не дан в срок", "Әрекетсіздік: жауап мерзімінде берілмеген", [76, 91, 17], "high"),
    "overdue": ("Нарушен срок рассмотрения обращения", "Жолданымды қарау мерзімі бұзылған", [76, 17], "high"),
    "extension": ("Продление срока — проверьте основание", "Мерзімді ұзарту — негізін тексеріңіз", [76], "warn"),
    "no_hearing": ("Отказ без заслушивания", "Тыңдаусыз бас тарту", [73, 66, 84], "high"),
    "maybe_hearing": ("Нет сведений о заслушивании", "Тыңдау туралы мәлімет жоқ", [73], "warn"),
    "letter": ("Отказ оформлен письмом вместо административного акта", "Бас тарту әкімшілік акт орнына хатпен ресімделген",
               [4, 77, 78, 80, 91], "high"),
    "no_appeal": ("В ответе не указан порядок обжалования", "Жауапта шағымдану тәртібі көрсетілмеген", [80, 92], "warn"),
    "ignored": ("Доводы обращения оставлены без ответа", "Жолданымның дәлелдері жауапсыз қалған", [79, 80, 72], "high"),
    "partial": ("Часть доводов рассмотрена неполно", "Дәлелдердің бір бөлігі толық қаралмаған", [79, 80], "warn"),
    "no_reason": ("Отказ без правового обоснования", "Құқықтық негіздемесіз бас тарту", [79, 80, 11], "high"),
    "formal": ("Отказ по формальным основаниям", "Формальды негіз бойынша бас тарту", [14, 15], "warn"),
    "redirect": ("Ссылка на чужую компетенцию", "Басқа органның құзыретіне сілтеме", [65], "info"),
}


def analyze(facts: dict, lang: str) -> dict:
    app, ans = facts.get("application") or "", facts.get("answer") or ""
    sig = answer_signals(ans) if ans else {}
    d_app = dt.date.fromisoformat(facts["date_app"]) if facts.get("date_app") else None
    d_ans = dt.date.fromisoformat(facts["date_answer"]) if facts.get("date_answer") else None
    now = today()
    found, notes, deadlines = [], {}, []

    def add(code, note):
        found.append(code)
        notes[code] = note

    deadline = add_workdays(d_app, TERM_DAYS) if d_app else None
    if deadline:
        deadlines.append({"label": L(lang, "Срок ответа по ст. 76 (15 раб. дней)", "76-бап бойынша жауап мерзімі (15 жұмыс күні)"),
                          "date": fmt(deadline)})
    if facts.get("no_answer"):
        if deadline and now > deadline:
            add("silence", L(lang, f"Обращение от {fmt(d_app)}: срок истёк {fmt(deadline)}, просрочка "
                                   f"{workdays_between(deadline, now)} раб. дн. С даты истечения срока считается, что в "
                                   "принятии акта отказано (ст. 91 ч. 2) — это можно обжаловать.",
                             f"{fmt(d_app)} жолданым: мерзім {fmt(deadline)} өтті, кешіктіру {workdays_between(deadline, now)} "
                             "жұмыс күні. Мерзім өткен күннен бастап актіні қабылдаудан бас тартылды деп саналады (91-бап 2-бөлік)."))
        elif deadline:
            deadlines.append({"label": L(lang, "Ответа пока нет, срок ещё не истёк", "Жауап әлі жоқ, мерзім өтпеген"),
                              "date": fmt(deadline)})
    if ans:
        if d_app and d_ans and deadline and d_ans > deadline:
            if sig.get("extension"):
                add("extension", L(lang, "В ответе упомянуто продление. Законно только по мотивированному решению "
                                         "руководителя (заместителя, руководителя аппарата), не более чем до 2 месяцев и с "
                                         "уведомлением вас (ст. 76 ч. 3). Запросите копию решения о продлении.",
                                   "Жауапта ұзарту айтылған. Бұл басшының уәжді шешімімен ғана, 2 айдан аспай және сізге "
                                   "хабарлай отырып заңды (76-бап 3-бөлік). Ұзарту туралы шешімнің көшірмесін сұратыңыз."))
            else:
                add("overdue", L(lang, f"Ответ от {fmt(d_ans)} при сроке до {fmt(deadline)}: просрочка "
                                       f"{workdays_between(deadline, d_ans)} раб. дн. (ст. 76 ч. 1–2).",
                                 f"{fmt(d_ans)} жауап, мерзім {fmt(deadline)} дейін: кешіктіру "
                                 f"{workdays_between(deadline, d_ans)} жұмыс күні (76-бап 1–2-бөліктер)."))
        if sig.get("refusal"):
            if facts.get("hearing") == "no":
                add("no_hearing", L(lang, "Перед отказом вас не уведомили о предварительном решении и не дали высказаться "
                                          "(не позднее чем за 3 рабочих дня до акта, ст. 73 ч. 1). Процедурное нарушение — "
                                          "основание отмены, если могло повлиять на результат (ст. 84 ч. 1).",
                                    "Бас тартар алдында сізге алдын ала шешім туралы хабарланбаған және ұстанымыңызды білдіруге "
                                    "мүмкіндік берілмеген (73-бап 1-бөлік). Бұл — күшін жою негізі (84-бап 1-бөлік)."))
            elif facts.get("hearing") != "yes" and not sig.get("hearing"):
                add("maybe_hearing", L(lang, "В ответе нет упоминания заслушивания. Если вас не уведомляли о предварительном "
                                             "решении — это нарушение ст. 73.",
                                       "Жауапта тыңдау туралы ештеңе жоқ. Алдын ала шешім туралы хабарланбаса — 73-бапты бұзу."))
            form = facts.get("act_form") or sig.get("form")
            if form == "letter":
                add("letter", L(lang, "Ответ назван письмом, но по сути отказывает в праве — это обременяющий административный "
                                      "акт (ст. 4). По обращению акт принимается только письменно с обоснованием и порядком "
                                      "обжалования (ст. 78 ч. 2, ст. 80); форма документа не лишает права обжаловать (ст. 91).",
                                "Жауап хат деп аталғанымен, мәні бойынша құқықтан бас тартады — бұл ауыртпалық түсіретін "
                                "әкімшілік акт (4-бап). Жолданым бойынша акт негіздемесімен және шағымдану тәртібімен жазбаша "
                                "қабылданады (78-бап 2-бөлік, 80-бап); құжат нысаны шағым жасау құқығынан айырмайды (91-бап)."))
            if not sig.get("appeal"):
                add("no_appeal", L(lang, "Нет указания, куда, в какой срок и как обжаловать (обязательно по ст. 80 ч. 5). "
                                         "Поэтому срок на жалобу — 6 месяцев вместо 3 (ст. 92 ч. 1-1).",
                                   "Қайда, қандай мерзімде және қалай шағым жасау керегі көрсетілмеген (80-бап 5-бөлік). "
                                   "Сондықтан шағым мерзімі 3 айдың орнына 6 ай (92-бап 1-1-бөлік)."))
            if sig.get("formal"):
                add("formal", L(lang, "Отказ ссылается на непредставленные документы. Требовать то, что не предусмотрено "
                                      "законом, запрещено (ст. 14); недостающие сведения орган истребует сам (ст. 15).",
                                "Бас тарту ұсынылмаған құжаттарға сілтейді. Заңда көзделмеген талап қоюға тыйым салынған "
                                "(14-бап); жетіспейтін мәліметті орган өзі сұратады (15-бап)."))
            if sig.get("short") and not sig.get("citation"):
                add("no_reason", L(lang, "Отказ короткий и без ссылок на нормы: акт должен быть законным и обоснованным "
                                         "(ст. 79), с описанием вопросов и обоснованием (ст. 80 ч. 1 пп. 4).",
                                   "Бас тарту қысқа әрі нормаларға сілтемесіз: акт заңды және негізделген болуы тиіс (79-бап), "
                                   "мәселелер мен негіздеме көрсетілуі керек (80-бап)."))
        if sig.get("redirect"):
            add("redirect", L(lang, "Если вопрос не в компетенции органа, он обязан сам перенаправить обращение уполномоченному "
                                    "органу не позднее 3 рабочих дней и уведомить вас (ст. 65), а не просто отказать.",
                              "Мәселе органның құзыретіне жатпаса, ол жолданымды 3 жұмыс күнінен кешіктірмей уәкілетті органға "
                              "өзі жолдап, сізге хабарлауы тиіс (65-бап)."))
    checks = check_demands(app, ans) if (app and ans) else []
    ign = [c for c in checks if c["status"] == "ignored"]
    part = [c for c in checks if c["status"] == "partial"]
    if ign:
        add("ignored", L(lang, f"Без ответа осталось доводов: {len(ign)} из {len(checks)}. Акт должен разрешать все вопросы "
                               "обращения и быть обоснованным (ст. 79, ст. 80 ч. 1 пп. 4), обстоятельства исследуются "
                               "всесторонне (ст. 72).",
                         f"Жауапсыз қалған дәлелдер: {len(checks)}-тен {len(ign)}. Акт жолданымның барлық мәселелерін шешуі "
                         "және негізделген болуы тиіс (79, 80-баптар), мән-жайлар жан-жақты зерттеледі (72-бап)."))
    elif part:
        add("partial", L(lang, f"Рассмотрены неполно: {len(part)} из {len(checks)} доводов.",
                         f"Толық қаралмағаны: {len(checks)}-тен {len(part)} дәлел."))
    # deadlines for the next step
    known = d_ans or (deadline if facts.get("no_answer") and deadline and now > deadline else None)
    if known:
        months = 6 if (ans and not sig.get("appeal")) else 3
        deadlines.append({"label": L(lang, f"Жалоба в вышестоящий орган — не позднее (ст. 92, {months} мес.)",
                                     f"Жоғары тұрған органға шағым — кешіктірмей (92-бап, {months} ай)"),
                          "date": fmt(add_months(known, months)),
                          "note": L(lang, "считается со дня, когда вы узнали об ответе/отказе",
                                    "жауап/бас тарту туралы білген күннен бастап")})
    deadlines.append({"label": L(lang, "Рассмотрение жалобы — 20 раб. дней (ст. 99); иск в СМАС — месяц со дня вручения решения по жалобе (ст. 136)",
                                 "Шағымды қарау — 20 жұмыс күні (99-бап); МАӘС-ке талап қою — шағым бойынша шешім табыс етілгеннен бастап бір ай (136-бап)"),
                      "date": ""})
    return {"found": found, "notes": notes, "checks": checks, "deadlines": deadlines, "signals": sig,
            "deadline": deadline.isoformat() if deadline else None}


# ---------------------------------------------------------------- Clause Graph
# remedy nodes: (text ru, text kz, articles); edges violation -> remedies per document kind
R = {
    "c_cancel": ("отменить обжалуемый административный акт (ответ)", "шағым жасалатын әкімшілік актінің (жауаптың) күшін жою", [100]),
    "c_remand": ("направить дело на новое рассмотрение с указанием допущенных нарушений: с заслушиванием (ст. 73), "
                 "рассмотрением всех доводов и принятием мотивированного акта (ст. 79–80)",
                 "істі жіберілген бұзушылықтарды көрсете отырып қайта қарауға жіберу: тыңдау (73-бап), барлық дәлелдерді "
                 "қарау және уәжді акт қабылдау (79–80-баптар)", [100, 73, 79, 80]),
    "c_act": ("обязать рассмотреть обращение по существу и принять административный акт в письменной форме",
              "жолданымды мәні бойынша қарап, жазбаша нысанда әкімшілік акт қабылдауға міндеттеу", [100, 78]),
    "c_check": ("проверить законность продления срока и соблюдение ст. 76", "мерзімді ұзартудың заңдылығын және 76-баптың сақталуын тексеру", [76]),
    "c_formal": ("не требовать документов, не предусмотренных законодательством, недостающие сведения истребовать самостоятельно",
                 "заңнамада көзделмеген құжаттарды талап етпеу, жетіспейтін мәліметтерді өз бетінше сұрату", [14, 15]),
    "l_contest": ("признать незаконным и отменить административный акт (ответ) — иск об оспаривании",
                  "әкімшілік актіні (жауапты) заңсыз деп танып, күшін жою — дау айту туралы талап қою", [132]),
    "l_compel": ("обязать ответчика принять благоприятный административный акт по обращению — иск о принуждении",
                 "жауапкерді жолданым бойынша қолайлы әкімшілік акт қабылдауға міндеттеу — мәжбүрлеу туралы талап қою", [133]),
    "l_action": ("обязать ответчика совершить действие: дать ответ по существу на все доводы обращения — иск о совершении действия",
                 "жауапкерді әрекет жасауға міндеттеу: жолданымның барлық дәлелдеріне мәні бойынша жауап беру — әрекет жасау туралы талап қою", [134]),
}
EDGES = {
    "silence": {"complaint": ["c_act"], "lawsuit": ["l_compel"]},
    "overdue": {"complaint": ["c_check"], "lawsuit": []},
    "extension": {"complaint": ["c_check"], "lawsuit": []},
    "no_hearing": {"complaint": ["c_cancel", "c_remand"], "lawsuit": ["l_contest", "l_compel"]},
    "maybe_hearing": {"complaint": ["c_remand"], "lawsuit": []},
    "letter": {"complaint": ["c_cancel", "c_act"], "lawsuit": ["l_contest", "l_compel"]},
    "no_appeal": {"complaint": [], "lawsuit": []},
    "ignored": {"complaint": ["c_remand"], "lawsuit": ["l_action"]},
    "partial": {"complaint": ["c_remand"], "lawsuit": ["l_action"]},
    "no_reason": {"complaint": ["c_cancel", "c_remand"], "lawsuit": ["l_contest"]},
    "formal": {"complaint": ["c_formal", "c_cancel"], "lawsuit": ["l_contest", "l_compel"]},
    "redirect": {"complaint": ["c_act"], "lawsuit": ["l_compel"]},
}


def build_draft(facts: dict, an: dict, lang: str) -> dict:
    kind = facts.get("doc_kind") or "complaint"
    found = an["found"]
    remedies = []
    for code in found:                        # walk the graph: violations -> remedies (dedup, order kept)
        for r in EDGES.get(code, {}).get(kind, []):
            if r not in remedies:
                remedies.append(r)
    if not remedies:
        remedies = ["c_remand"] if kind == "complaint" else ["l_contest"]
    cited = []
    for code in found:
        cited += V[code][2]
    for r in remedies:
        cited += R[r][2]
    cited += [91, 92, 93, 99, 100] if kind == "complaint" else [102, 129, 131, 136]
    cited = sorted({n for n in cited if n in articles()["by_num"]})
    d_app = fmt(facts["date_app"]) if facts.get("date_app") else L(lang, "[дата обращения]", "[жолданым күні]")
    if facts.get("no_answer"):
        ans_line = L(lang, "Ответ в установленный срок не получен.", "Белгіленген мерзімде жауап алынған жоқ.")
    else:
        d_ans = fmt(facts["date_answer"]) if facts.get("date_answer") else L(lang, "[дата]", "[күні]")
        ans_line = L(lang, f"Получен ответ от {d_ans} № [номер].", f"{d_ans} № [нөмірі] жауап алынды.")
    demands = [c["req"] for c in an["checks"]] or extract_demands(facts.get("application") or "")
    subj = "; ".join(d[:220].rstrip(" .;:,") for d in demands[:4]) or L(lang, "[суть обращения]", "[жолданымның мәні]")
    out = []
    if kind == "complaint":
        out += [L(lang, "В [наименование вышестоящего органа / должностного лица]",
                  "[Жоғары тұрған органның / лауазымды адамның атауы]"),
                L(lang, "через [орган, давший ответ] (ст. 91 ч. 4 АППК РК)", "[жауап берген орган] арқылы (ҚР ӘРПК 91-бап 4-бөлік)"),
                L(lang, "от [Ф.И.О., адрес, контакты — впишите сами, сервис их не хранит]",
                  "[Т.А.Ә., мекенжай, байланыс — өзіңіз жазыңыз, сервис оларды сақтамайды]"),
                "", L(lang, "ЖАЛОБА", "ШАҒЫМ"),
                L(lang, "на административный акт, действие (бездействие) в административном (досудебном) порядке",
                  "әкімшілік актіге, әрекетке (әрекетсіздікке) әкімшілік (сотқа дейінгі) тәртіппен"), ""]
    else:
        out += [L(lang, "В специализированный межрайонный административный суд [город] (ст. 102 АППК РК)",
                  "[Қала] мамандандырылған ауданаралық әкімшілік сотына (ҚР ӘРПК 102-бап)"),
                L(lang, "Истец: [Ф.И.О., адрес, контакты — впишите сами]", "Талапкер: [Т.А.Ә., мекенжай, байланыс — өзіңіз жазыңыз]"),
                L(lang, "Ответчик: [наименование административного органа, адрес]", "Жауапкер: [әкімшілік органның атауы, мекенжайы]"),
                "", L(lang, "АДМИНИСТРАТИВНЫЙ ИСК", "ӘКІМШІЛІК ТАЛАП ҚОЮ"), ""]
    out += [L(lang, "1. Обстоятельства", "1. Мән-жайлар"),
            L(lang, f"{d_app} я подал(а) обращение, в котором просил(а): {subj}. {ans_line}",
              f"{d_app} мен жолданым бердім, онда: {subj}. {ans_line}")]
    if kind == "lawsuit":
        pre = facts.get("complaint_done")
        out.append(L(lang, "Досудебный порядок соблюдён: жалоба подана, решение по ней получено [дата, №]." if pre == "yes" else
                     "[Внимание: по ст. 91 ч. 5 в суд обращаются после досудебного обжалования, если закон не предусматривает "
                     "иное. Сначала подайте жалобу или укажите норму, позволяющую обратиться в суд напрямую.]",
                     "Сотқа дейінгі тәртіп сақталды: шағым берілді, ол бойынша шешім алынды [күні, №]." if pre == "yes" else
                     "[Назар аударыңыз: 91-баптың 5-бөлігі бойынша, заңда өзгеше көзделмесе, сотқа сотқа дейінгі шағымнан кейін "
                     "жүгінеді. Алдымен шағым беріңіз.]"))
    out += ["", L(lang, "2. Допущенные нарушения", "2. Жіберілген бұзушылықтар")]
    if found:
        for i, code in enumerate(found, 1):
            arts = ", ".join(str(n) for n in V[code][2])
            ref = L(lang, f"ст. {arts} АППК РК", f"ҚР ӘРПК {arts}-баптары")
            out.append(f"2.{i}. {L(lang, V[code][0], V[code][1])} ({ref}). {an['notes'][code]}")
        ign = [c for c in an["checks"] if c["status"] != "ok"]
        if ign:
            out.append(L(lang, "Доводы, оставленные без ответа или рассмотренные неполно:",
                         "Жауапсыз қалған немесе толық қаралмаған дәлелдер:"))
            out += [f"   – «{c['req'][:300]}»" for c in ign[:6]]
    else:
        out.append(L(lang, "[Автоматические проверки явных нарушений не нашли — опишите, с чем вы не согласны.]",
                     "[Автоматты тексерулер айқын бұзушылық таппады — неге келіспейтініңізді жазыңыз.]"))
    out += ["", L(lang, "3. Правовое обоснование", "3. Құқықтық негіздеме"),
            L(lang, "Административный орган обязан действовать законно (ст. 7), защищать права участника (ст. 9), "
                    "толковать сомнения в его пользу (ст. 12) и не злоупотреблять формальными требованиями (ст. 14). "
                    "Нарушение процедуры — основание отмены акта (ст. 84 ч. 1).",
              "Әкімшілік орган заңды әрекет етуге (7-бап), қатысушының құқықтарын қорғауға (9-бап), күмәнді оның пайдасына "
              "түсіндіруге (12-бап) және формальды талаптарды теріс пайдаланбауға (14-бап) міндетті. Рәсімді бұзу — актінің "
              "күшін жою негізі (84-бап 1-бөлік)."), ""]
    if kind == "complaint":
        out.append(L(lang, "На основании изложенного, руководствуясь ст. 91–93, 100 АППК РК, ПРОШУ:",
                     "Жоғарыда баяндалғанның негізінде, ҚР ӘРПК 91–93, 100-баптарын басшылыққа ала отырып, СҰРАЙМЫН:"))
    else:
        out.append(L(lang, "На основании изложенного, руководствуясь ст. 131–136 АППК РК, ПРОШУ СУД:",
                     "Жоғарыда баяндалғанның негізінде, ҚР ӘРПК 131–136-баптарын басшылыққа ала отырып, СОТТАН СҰРАЙМЫН:"))
    for i, r in enumerate(remedies, 1):
        out.append(f"{i}) {L(lang, R[r][0], R[r][1])};")
    if kind == "lawsuit":
        out.append(f"{len(remedies) + 1}) " + L(lang, "истребовать у ответчика материалы административного дела (ст. 16, 129).",
                                                 "жауапкерден әкімшілік іс материалдарын талап ету (16, 129-баптар)."))
    out += ["", L(lang, "Приложения: копия обращения; копия ответа (при наличии); иные документы.",
                  "Қосымшалар: жолданымның көшірмесі; жауаптың көшірмесі (бар болса); өзге құжаттар."),
            L(lang, "Дата: ____________    Подпись: ____________", "Күні: ____________    Қолы: ____________"), "",
            L(lang, "Нормы (АППК РК, adilet.zan.kz): ст. ", "Нормалар (ҚР ӘРПК, adilet.zan.kz): ") + ", ".join(
                str(n) for n in cited) + L(lang, "", "-баптар") + " — " + adilet(lang),
            L(lang, "Проект собран автоматически по шаблонам без ИИ. Это не юридическая консультация: сверьте нормы и сроки "
                    "с действующей редакцией и при необходимости обратитесь к юристу.",
              "Жоба ЖИ-сыз үлгілер бойынша автоматты түрде құрылды. Бұл заң кеңесі емес: нормалар мен мерзімдерді қолданыстағы "
              "редакциямен салыстырыңыз.")]
    return {"kind": kind, "text": "\n".join(out), "articles": cited, "remedies": remedies}


# ---------------------------------------------------------------- dialogue state machine
def _facts() -> dict:
    return {"application": None, "answer": None, "no_answer": False, "date_app": None, "date_app_guess": None,
            "date_answer": None, "hearing": None, "act_form": None, "doc_kind": None, "complaint_done": None,
            "skipped": []}


def new_state(lang: str) -> dict:
    st = {"v": 1, "lang": lang, "stage": "ask_application", "facts": _facts(), "history": [], "created": int(time.time()),
          "cases": 0}
    q, opts = _question(st)
    _say(st, L(lang, "Здравствуйте! Я автономный помощник по АППК РК: работаю без ИИ и внешних сервисов, по шагам "
                     "проверю ответ госоргана на процедурные нарушения и соберу проект жалобы или иска.\n\n",
               "Сәлеметсіз бе! Мен ҚР ӘРПК бойынша автономды көмекшімін: ЖИ-сыз және сыртқы сервистерсіз жұмыс істеймін, "
               "мемлекеттік органның жауабын рәсімдік бұзушылықтарға қадамдап тексеріп, шағым немесе талап қою жобасын жасаймын.\n\n") + q,
         [], opts)
    return st


def _say(st, text, cards=None, options=None, draft=None):
    msg = {"r": "a", "t": text, "ts": int(time.time())}
    if cards:
        msg["c"] = cards
    if options:
        msg["o"] = options
    if draft:
        msg["d"] = draft
    st["history"].append(msg)
    return msg


def _question(st) -> tuple[str, list]:
    """The next missing fact -> (question, quick replies); sets st['stage']."""
    f, lang = st["facts"], st["lang"]
    sk = set(f["skipped"])
    ans_sig = answer_signals(f["answer"]) if f["answer"] else {}
    if not f["application"]:
        st["stage"] = "ask_application"
        return (L(lang, "Шаг 1. Вставьте текст вашего обращения (заявления) в госорган. Личные данные можно не убирать — "
                        "имена, ИИН, телефоны и адреса скрываются автоматически до сохранения.",
                  "1-қадам. Мемлекеттік органға берген жолданымыңыздың (өтінішіңіздің) мәтінін қойыңыз. Жеке деректер "
                  "сақталар алдында автоматты түрде жасырылады."), [])
    if not f["answer"] and not f["no_answer"]:
        st["stage"] = "ask_answer"
        return (L(lang, "Шаг 2. Вставьте текст ответа госоргана. Если ответа нет — нажмите «Ответа нет».",
                  "2-қадам. Мемлекеттік органның жауап мәтінін қойыңыз. Жауап жоқ болса — «Жауап жоқ» басыңыз."),
                [L(lang, "Ответа нет", "Жауап жоқ")])
    if not f["date_app"] and "date_app" not in sk:
        st["stage"] = "ask_date_app"
        opts = [fmt(f["date_app_guess"])] if f.get("date_app_guess") else []
        return (L(lang, "Когда обращение зарегистрировано (дата)? Нужна для подсчёта 15 рабочих дней по ст. 76. "
                        "Например: 15.03.2026.",
                  "Жолданым қашан тіркелді (күні)? 76-бап бойынша 15 жұмыс күнін есептеу үшін керек. Мысалы: 15.03.2026."),
                opts + [L(lang, "Не знаю", "Білмеймін")])
    if f["answer"] and not f["date_answer"] and "date_answer" not in sk:
        st["stage"] = "ask_date_answer"
        return (L(lang, "Какой датой подписан ответ (или когда вы его получили)?",
                  "Жауапқа қай күні қол қойылды (немесе қашан алдыңыз)?"), [L(lang, "Не знаю", "Білмеймін")])
    if ans_sig.get("refusal") and not ans_sig.get("hearing") and f["hearing"] is None and "hearing" not in sk:
        st["stage"] = "ask_hearing"
        return (L(lang, "Перед отказом вас уведомляли о предварительном решении и давали высказаться (заслушивание, ст. 73)?",
                  "Бас тартар алдында сізге алдын ала шешім туралы хабарлап, пікіріңізді айтуға мүмкіндік берді ме (тыңдау, 73-бап)?"),
                [L(lang, "Да", "Иә"), L(lang, "Нет", "Жоқ"), L(lang, "Не помню", "Есімде жоқ")])
    if ans_sig.get("refusal") and ans_sig.get("form") is None and f["act_form"] is None and "act_form" not in sk:
        st["stage"] = "ask_act_form"
        return (L(lang, "Как оформлен ответ: как решение/приказ (административный акт) или как письмо «сообщаем/разъясняем»?",
                  "Жауап қалай ресімделген: шешім/бұйрық (әкімшілік акт) ме, әлде «хабарлаймыз/түсіндіреміз» деген хат па?"),
                [L(lang, "Письмо", "Хат"), L(lang, "Решение / приказ", "Шешім / бұйрық"), L(lang, "Не знаю", "Білмеймін")])
    if not f["doc_kind"]:
        st["stage"] = "ask_doc_kind"
        return (L(lang, "Что готовим? Обычно сначала — досудебная жалоба в вышестоящий орган (ст. 91), затем иск в СМАС.",
                  "Не дайындаймыз? Әдетте алдымен — жоғары тұрған органға сотқа дейінгі шағым (91-бап), содан кейін МАӘС-ке талап қою."),
                [L(lang, "Жалоба", "Шағым"), L(lang, "Иск в суд", "Сотқа талап қою")])
    if f["doc_kind"] == "lawsuit" and f["complaint_done"] is None and "complaint_done" not in sk:
        st["stage"] = "ask_complaint_done"
        return (L(lang, "Вы уже подавали жалобу в вышестоящий орган и получили по ней решение?",
                  "Жоғары тұрған органға шағым беріп, ол бойынша шешім алдыңыз ба?"),
                [L(lang, "Да", "Иә"), L(lang, "Нет", "Жоқ")])
    st["stage"] = "done"
    return "", []


def _date_or_none(text, latest=False):
    ds = find_dates(text)
    if not ds:
        return None
    return max(ds) if latest else ds[0]


def _absorb(st, text) -> str | None:
    """Put the user's message into the fact the current stage asks for. Returns a hint when not understood."""
    f, lang, stage = st["facts"], st["lang"], st["stage"]
    t = text.strip()
    if stage == "ask_application":
        if len(t) < 30:
            return L(lang, "Это слишком коротко для текста обращения. Вставьте его целиком.",
                     "Жолданым мәтіні үшін тым қысқа. Оны толық қойыңыз.")
        f["application"] = t
        d = _date_or_none(t, latest=True)
        f["date_app_guess"] = d.isoformat() if d else None
        return None
    if stage == "ask_answer":
        if _NO_ANSWER.search(t) and len(t) < 80:
            f["no_answer"] = True
            return None
        if len(t) < 30:
            return L(lang, "Вставьте полный текст ответа или нажмите «Ответа нет».",
                     "Жауаптың толық мәтінін қойыңыз немесе «Жауап жоқ» басыңыз.")
        f["answer"] = t
        d = _date_or_none(t, latest=True)       # the answer cites the application date too: take the latest
        if d:
            f["date_answer"] = d.isoformat()
        return None
    if stage in ("ask_date_app", "ask_date_answer"):
        key = "date_app" if stage == "ask_date_app" else "date_answer"
        d = _date_or_none(t)
        if d:
            if d > today():
                return L(lang, "Дата в будущем — проверьте.", "Күн болашақта — тексеріңіз.")
            f[key] = d.isoformat()
        elif _UNKNOWN.search(t):
            f["skipped"].append(key)
        else:
            return L(lang, "Не распознал дату. Пример: 15.03.2026 или «15 марта 2026».",
                     "Күнді тани алмадым. Мысалы: 15.03.2026 немесе «2026 жылғы 15 наурыз».")
        return None
    if stage in ("ask_hearing", "ask_complaint_done"):
        key = "hearing" if stage == "ask_hearing" else "complaint_done"
        if _NO.search(t):
            f[key] = "no"
        elif _YES.search(t):
            f[key] = "yes"
        elif _UNKNOWN.search(t):
            f["skipped"].append(key)
            if key == "hearing":
                f[key] = "unknown"
        else:
            return L(lang, "Ответьте «да», «нет» или «не помню».", "«Иә», «жоқ» немесе «есімде жоқ» деп жауап беріңіз.")
        return None
    if stage == "ask_act_form":
        if _LETTER_ANS.search(t):
            f["act_form"] = "letter"
        elif _ACT_ANS.search(t):
            f["act_form"] = "act"
        elif _UNKNOWN.search(t):
            f["skipped"].append("act_form")
        else:
            return L(lang, "Напишите «письмо» или «решение».", "«Хат» немесе «шешім» деп жазыңыз.")
        return None
    if stage == "ask_doc_kind":
        if _KIND_L.search(t) and not _KIND_C.search(t):
            f["doc_kind"] = "lawsuit"
        elif _KIND_C.search(t) or _UNKNOWN.search(t):
            f["doc_kind"] = "complaint"
        else:
            return L(lang, "Напишите «жалоба» или «иск».", "«Шағым» немесе «талап қою» деп жазыңыз.")
        return None
    return None


def _result(st, an, draft) -> tuple[str, list]:
    lang = st["lang"]
    cards = []
    for code in an["found"]:
        t_ru, t_kz, arts, sev = V[code]
        cards.append({"type": "violation", "sev": sev, "title": L(lang, t_ru, t_kz), "text": an["notes"][code], "arts": arts})
    if an["checks"]:
        cards.append({"type": "check", "title": L(lang, "Доводы обращения ↔ абзацы ответа (BM25 + косинус)",
                                                  "Жолданым дәлелдері ↔ жауап абзацтары (BM25 + косинус)"),
                      "items": an["checks"]})
    if an["deadlines"]:
        cards.append({"type": "deadline", "title": L(lang, "Сроки", "Мерзімдер"), "items": an["deadlines"]})
    nums = []
    for code in an["found"]:
        nums += V[code][2]
    f = st["facts"]
    nums += search_articles(" ".join(x for x in (f.get("application"), f.get("answer")) if x), 4)
    seen = []
    for n in nums:
        if n not in seen and n in articles()["by_num"]:
            seen.append(n)
    cards += [norm_card(n, lang) for n in seen[:8]]
    high = sum(1 for c in an["found"] if V[c][3] == "high")
    kind = L(lang, "жалобы" if draft["kind"] == "complaint" else "иска", "шағым" if draft["kind"] == "complaint" else "талап қою")
    head = (L(lang, f"Готово. Найдено нарушений: {len(an['found'])} (существенных: {high}). Ниже карточки и проект {kind}.",
              f"Дайын. Табылған бұзушылықтар: {len(an['found'])} (елеулі: {high}). Төменде карточкалар және {kind} жобасы.")
            if an["found"] else
            L(lang, f"Явных процедурных нарушений автоматически не найдено. Ниже нормы, сроки и проект {kind} — допишите свои доводы.",
              f"Айқын рәсімдік бұзушылықтар табылмады. Төменде нормалар, мерзімдер және {kind} жобасы."))
    head += L(lang, "\n\nДальше можно: «иск» / «жалоба» — пересобрать документ; уточнить факт («заслушивания не было», "
                    "новую дату); «заново» — новое дело; или задать вопрос — подберу нормы.",
              "\n\nӘрі қарай: «талап қою» / «шағым» — құжатты қайта жинау; фактіні нақтылау («тыңдау болған жоқ», жаңа күн); "
              "«басынан» — жаңа іс; немесе сұрақ қойыңыз — нормаларды іріктеймін.")
    return head, cards


def _finish(st) -> dict:
    an = analyze(st["facts"], st["lang"])
    draft = build_draft(st["facts"], an, st["lang"])
    text, cards = _result(st, an, draft)
    lang = st["lang"]
    opts = [L(lang, "Иск в суд", "Сотқа талап қою") if draft["kind"] == "complaint" else L(lang, "Жалоба", "Шағым"),
            L(lang, "Заново", "Басынан")]
    _say(st, text, cards, opts, draft)
    st["last_found"] = an["found"]
    return {"reply": text, "cards": cards, "options": opts, "draft": draft}


def _followup(st, t) -> dict | None:
    """Free messages once the draft is ready: corrections re-run the graph, anything else is a norm search."""
    f, lang = st["facts"], st["lang"]
    low = norm_text(t)
    changed = False
    if _KIND_L.search(t) and len(t) < 40 and not _KIND_C.search(t):
        f["doc_kind"], changed = "lawsuit", True
        if f["complaint_done"] is None:
            return None                       # ask about the pre-trial complaint first
    elif _KIND_C.search(t) and len(t) < 40:
        f["doc_kind"], changed = "complaint", True
    elif re.search(r"(заслушиван|тыңдау)\w*\s+(не было|не проводил|болған жоқ|болмады)|не уведомля|не заслушива", low):
        f["hearing"], changed = "no", True
    elif re.search(r"(заслушиван|тыңдау)\w*\s+(было|проводил|болды)", low):
        f["hearing"], changed = "yes", True
    elif re.search(r"\bписьм|\bхат\b", low) and len(t) < 60:
        f["act_form"], changed = "letter", True
    elif find_dates(t) and len(t) < 80:
        d = find_dates(t)[0]
        if re.search(r"ответ|жауап", low):
            f["date_answer"] = d.isoformat()
        else:
            f["date_app"] = d.isoformat()
        changed = True
    elif _DRAFT.match(t):
        changed = True
    if changed:
        return _finish(st)
    nums = search_articles(t, 4)
    if not nums:
        text = L(lang, "Не нашёл подходящих норм в справочнике (43 статьи АППК). Переформулируйте вопрос.",
                 "Анықтамалықтан (ӘРПК-нің 43 бабы) сәйкес нормалар таппадым. Сұрақты басқаша қойыңыз.")
        _say(st, text)
        return {"reply": text, "cards": [], "options": [], "draft": None}
    cards = [norm_card(n, lang) for n in nums]
    text = L(lang, "Подходящие нормы по вашему вопросу:", "Сұрағыңызға сәйкес нормалар:")
    _say(st, text, cards)
    return {"reply": text, "cards": cards, "options": [], "draft": None}


def step(st: dict, text: str, lang: str = None) -> dict:
    """One user turn (text is already PII-scrubbed). Mutates st; returns the assistant's turn."""
    if lang in ("ru", "kz"):
        st["lang"] = lang
    lang = st["lang"]
    t = (text or "").strip()
    if not t:
        q, opts = _question(st)
        if st["stage"] == "done":
            return _finish(st)
        _say(st, q, None, opts)
        return {"reply": q, "cards": [], "options": opts, "draft": None}
    st["history"].append({"r": "u", "t": t, "ts": int(time.time())})
    if _RESTART.match(t):
        st["facts"], st["cases"] = _facts(), st.get("cases", 0) + 1
        st.pop("last_found", None)
        q, opts = _question(st)
        text = L(lang, "Начинаем новое дело (прежняя переписка осталась выше). ", "Жаңа істі бастаймыз. ") + q
        _say(st, text, None, opts)
        return {"reply": text, "cards": [], "options": opts, "draft": None}
    if st["stage"] == "done":
        res = _followup(st, t)
        if res is not None:
            return res
        q, opts = _question(st)
        _say(st, q, None, opts)
        return {"reply": q, "cards": [], "options": opts, "draft": None}
    hint = _absorb(st, t)
    if hint:
        _say(st, hint, None, _question(st)[1])
        return {"reply": hint, "cards": [], "options": _question(st)[1], "draft": None}
    pre = []
    f = st["facts"]
    if st["stage"] == "ask_answer" and f.get("date_answer"):
        pre.append(L(lang, f"Дату ответа беру из текста: {fmt(f['date_answer'])} (если неверно — напишите «ответ от ДД.ММ.ГГГГ» позже).",
                     f"Жауап күнін мәтіннен алдым: {fmt(f['date_answer'])}."))
    q, opts = _question(st)
    if st["stage"] == "done":
        res = _finish(st)
        if pre:
            res["reply"] = "\n".join(pre) + "\n\n" + res["reply"]
            st["history"][-1]["t"] = res["reply"]
        return res
    cards = []
    if st["stage"] in ("ask_date_app", "ask_hearing") and f.get("answer"):
        sig = answer_signals(f["answer"])     # proactive: show what was already noticed
        if sig.get("refusal"):
            cards.append({"type": "violation", "sev": "info",
                          "title": L(lang, "Вижу в ответе отказ", "Жауапта бас тарту бар"),
                          "text": L(lang, "Проверю заслушивание, форму акта, обоснование и порядок обжалования.",
                                    "Тыңдауды, акт нысанын, негіздемені және шағымдану тәртібін тексеремін."), "arts": [4, 73, 80]})
    text = "\n".join(pre + [q])
    _say(st, text, cards, opts)
    return {"reply": text, "cards": cards, "options": opts, "draft": None}


def trim(st: dict) -> None:
    if len(st["history"]) > MAX_HISTORY:
        st["trimmed"] = st.get("trimmed", 0) + len(st["history"]) - MAX_HISTORY
        st["history"] = st["history"][-MAX_HISTORY:]
