"""Khalen AI V2.1 — the one thinking pipeline for /pilot-agent: parse -> profile -> gather the contours in parallel ->
synthesize -> smart chips. Legal dialogues stay with pilot_engine (the legal contour), unchanged.

1. Parse (understand()): lemmas (pymorphy3), the word / topic asked about, tone and turn kind (memory_graph), and the
   request profile — chat | self | dict | wiki | news | howto | essay | legal. Rules first (a greeting, a question about
   Khalen AI, «что значит слово …»), then agent.route() for legal / web / essay, then the encyclopedic phrasing.
2. Gather (gather()): the contours a profile needs run together through asyncio.gather — the golden library
   (data/golden_library.db, FTS5 on disk), Wikipedia and Wiktionary (official MediaWiki API, cache + Single-Flight),
   the news cascade (RSS / Brave / …). A contour that fails or times out just contributes nothing.
3. Synthesize: extractive (synthesizer.rank — BM25 + rubert-tiny2 cosine + LexRank, semantic duplicates dropped);
   the AI marking (Art. 21, Law 230-VIII) first; source cards with the licence for Wikipedia / Wiktionary.
4. Chips (options): from the answer's own topic — section headings of the article for a science question, the word's
   synonyms / origin for a dictionary question, starter topics for a greeting.
A greeting or small talk never ends in «не нашёл норм»: the dialogue contour answers from the conversation graph."""
import asyncio
import datetime as dt
import os
import random
import re
import time

from engine import knowledge_sources as ks
from engine import synthesizer

L = lambda lang, ru, kz: kz if lang == "kz" else ru  # noqa: E731
BUDGET = 20.0
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_GREET = re.compile(r"^\W*(здаров\w*|здоров\w*|здравству\w*|здрасьте|привет\w*|приветствую|хай|хелло|хеллоу|hello|hi|hey|"
                    r"салам\w*|сәлем\w*|салем\w*|ассалау\w*|добр(ый|ое|ого) (день|утро|вечер|времени)|доброй ночи|"
                    r"қайырлы (таң|күн|кеш)|йо|ку|qq)\b", re.I)
_SMALL = re.compile(r"(?<!\w)(как (у тебя )?дела|как ты\b|как поживаешь|как настроение|чем занят|что делаешь|қалайсың|"
                    r"қал қалай|жағдай қалай|ты (тут|здесь)|ты жив)", re.I)
_THANKS = re.compile(r"^\W*(спасибо|благодарю|спс|пасиб\w*|рахмет|рақмет|сау бол|thanks|thank you)\b", re.I)
_BYE = re.compile(r"^\W*(пока|до свидания|до встречи|всего (доброго|хорошего)|спокойной ночи|сау болыңыз|көріскенше|bye)\b", re.I)
_SELF = re.compile(r"(?<!\w)(кто ты|ты кто|что ты (умеешь|можешь|такое)|чем (ты )?(можешь )?помочь|расскажи о себе|"
                   r"кто тебя (создал|сделал|написал|придумал)|кто (твой|ваш) (автор|создатель)|как ты (устроен|работаешь|думаешь)|"
                   r"ты (нейросеть|бот|робот|человек|chatgpt|gpt|чатгпт)|что такое khalen|khalen ai|кхален|халин|"
                   r"твои принципы|какие у тебя принципы|откуда (ты берёшь|ты берешь|берёшь|берешь) (информаци|данн|знани)|"
                   r"сен кімсің|не істей аласың|сені кім (жасады|жазды)|про arnur|кто такой khalen)", re.I)
_DEFINE = re.compile(r"(?<!\w)(что такое|что значит|что означает|кто так(ой|ая|ие)|кто был|кто была|как устроен\w*|"
                     r"как работает|как работают|принцип (работы|действия)|почему|зачем нужн\w*|чем отличается|"
                     r"расскажи (о|об|про)|объясни\w*|история\s|деген не|дегеніміз не|қалай жұмыс)", re.I)
_NEWSQ = re.compile(r"(?<!\w)(что нового|что слышно|что пишут|новост\w*|последние (события|известия)|не жаңалық|жаңалық\w*)", re.I)
_SELF_SECTIONS = [(r"устроен|работаешь|думаешь|архитектур|откуда .*(информаци|данн|знани)", "Как устроен"),
                  (r"принцип", "Принципы"), (r"создал|сделал|написал|придумал|автор|создатель|кім (жасады|жазды)", "Автор"),
                  (r"умеешь|можешь|помочь|не істей", "Чем Khalen AI может помочь"), (r"не умеешь|ограничени", "Ограничения"),
                  (r"прав|кодекс|закон|аппк", "Правовой контур")]
_SECTION = re.compile(r"^(.{2,120}?):\s+(.{2,120})$")

PROFILES = ("chat", "self", "dict", "wiki", "think", "follow", "news", "howto", "essay", "legal")
KNOWLEDGE = ("dict", "wiki", "think", "follow", "essay", "howto", "self", "news")
_DEBATE = re.compile(r"(?<!\w)(что важнее|что лучше|лучше ли|хорошо или плохо|за и против|прав ли|можно ли считать|может ли|"
                     r"должен ли|должна ли|в чём (суть|смысл)|есть ли смысл|почему (люди|человек|мы|мир)|"
                     r"неизбежн\w*|опасен ли|заменит ли|может (ли )?(машина|ии|робот|компьютер|человек)|(машина|ии|робот|компьютер)\w* (может|способ\w*|умеет)|не маңызды|мәні неде)", re.I)


def _greeting_only(t: str) -> bool:
    rest = _GREET.sub("", t).strip(" ,.!?)👋🙂😊")
    return bool(_GREET.match(t)) and (not rest or len(rest.split()) <= 3 and not _DEFINE.search(rest))


def understand(st: dict, text: str) -> dict:
    """{"profile", "why", "word", "topic", "lemmas", "turn", "tone"} — the semantic parse of one message."""
    import pilot_engine as pe
    from engine import agent, memory_graph
    from engine.text import lemmas
    t = (text or "").strip()
    low = pe.norm_text(t)
    out = {"profile": "legal", "why": "legal", "word": None, "topic": ks.topic_words(t), "lemmas": lemmas(t)[:12],
           "turn": memory_graph.turn_kind(t) if t else "meta", "tone": pe.detect_tone(t)[0] if t else None}
    if not t or st.get("mode") == "appk":
        return out
    out["mood"] = memory_graph.tone(t)
    if st.get("profile") in KNOWLEDGE:                 # the thread of a knowledge conversation goes on
        fu = memory_graph.followup(st, t)
        if fu:
            return {**out, "profile": "follow", "why": "thread:" + fu["kind"], "follow": fu}
    legal_signal = bool(pe.detect(t) or pe.detect_act(t) or pe.consult_intent(t) or agent._LEGAL.search(low)
                        or pe._PROBLEM.search(low))
    case_reply = pe._has_case(st) and (pe._YES.match(t) or pe._NO.match(t) or st.get("stage") in ("asked", "oral", "clarify"))
    last = next((m for m in reversed(st.get("history") or []) if m.get("r") == "a"), {})
    if t in (last.get("o") or []) and st.get("profile") in KNOWLEDGE:
        prof = "dict" if ks.dictionary_word(t) else st["profile"]           # a smart chip continues its own contour
        return {**out, "profile": prof, "why": "chip", "word": ks.dictionary_word(t)}
    if _SELF.search(low) and not case_reply:
        return {**out, "profile": "self", "why": "self"}
    if not legal_signal and not case_reply:
        if _greeting_only(t) or _SMALL.search(low) and len(t.split()) <= 6 or \
                (_THANKS.match(t) or _BYE.match(t)) and len(t.split()) <= 5 and not pe._has_case(st):
            return {**out, "profile": "chat", "why": "dialogue"}
    strict_legal = bool(pe.detect(t) or pe.detect_act(t) or pe._PROBLEM.search(low))
    if not case_reply and not strict_legal and (out["mood"] == "philosophical" or _DEBATE.search(low)):
        return {**out, "profile": "think", "why": "reflection"}   # «закон или справедливость?» is philosophy, not a case
    word = ks.dictionary_word(t)
    if word and not case_reply:
        return {**out, "profile": "dict", "why": "dictionary", "word": word}
    r = agent.route(st, t)
    if r["mode"] == "essay":
        return {**out, "profile": "essay", "why": r["why"]}
    if r["mode"] == "legal" and r["why"] == "legal" and not legal_signal and not pe._has_case(st):
        gap = agent._semantic_web(t)                   # no legal signal at all: law only if the meaning is legal
        if gap is None or gap > -0.02:
            return {**out, "profile": "think" if out["mood"] in ("philosophical", "skeptic") else "wiki", "why": "not-legal"}
    if r["mode"] == "legal":
        return {**out, "why": r["why"], "practice": r.get("practice", False),
                "define": bool(_DEFINE.search(low)) and not pe._has_case(st)}
    kind = synthesizer.profile(t)
    if kind == "news" or _NEWSQ.search(low):
        return {**out, "profile": "news", "why": r["why"]}
    if kind == "howto":
        return {**out, "profile": "howto", "why": r["why"]}
    return {**out, "profile": "wiki", "why": r["why"]}


# ---------------------------------------------------------------- the dialogue contour (no retrieval, no stubs)
def _almaty_hour() -> int:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5)).hour


def _starter_chips(lang: str) -> list[str]:
    return [L(lang, "Что ты умеешь?", "Не істей аласың?"), L(lang, "Разобрать мою ситуацию по закону", "Жағдайымды заң бойынша талдау"),
            L(lang, "Что нового в Казахстане?", "Қазақстанда не жаңалық?"), L(lang, "Что значит слово «пассионарность»?",
                                                                              "«Пассионарлық» сөзі нені білдіреді?")]


def dialogue(st: dict, text: str, lang: str) -> dict:
    import pilot_engine as pe
    t = (text or "").strip()
    low = pe.norm_text(t)
    seen = sum(1 for m in st.get("history", []) if m.get("r") == "u")
    case = pe._has_case(st)
    chips = _starter_chips(lang)
    if _THANKS.match(t):
        reply = random.choice([L(lang, "Пожалуйста! Обращайтесь — я здесь.", "Оқасы жоқ! Келіңіз — мен осындамын."),
                               L(lang, "Рад помочь. Если появится ещё вопрос — пишите.", "Көмектескеніме қуаныштымын. Тағы сұрақ болса — жазыңыз.")])
        return {"reply": reply, "cards": [], "options": chips[:3]}
    if _BYE.match(t):
        return {"reply": L(lang, "До встречи! Если что-то случится или станет интересно — я на связи.",
                           "Кездескенше! Бірдеңе болса не қызық болса — мен байланыстамын."), "cards": [], "options": []}
    informal = bool(re.match(r"\W*(здаров|здоров|привет|хай|хелло|йо|ку|салам|сәлем|салем|qq|hey|hi)", low))
    h = _almaty_hour()
    if informal:
        hello = random.choice([L(lang, "Здорово! 👋", "Сәлем! 👋"), L(lang, "Привет-привет! 👋", "Сәлем! 👋"),
                               L(lang, "Здравствуй! Рад тебя видеть 👋", "Сәлем! Көргеніме қуаныштымын 👋")])
    else:
        hello = (L(lang, "Доброе утро!", "Қайырлы таң!") if 5 <= h < 12 else L(lang, "Добрый день!", "Қайырлы күн!")
                 if 12 <= h < 18 else L(lang, "Добрый вечер!", "Қайырлы кеш!") if 18 <= h < 23 else L(lang, "Доброй ночи!", "Қайырлы түн!"))
    if _SMALL.search(low) and not _GREET.match(t):
        hello = random.choice([L(lang, "Всё работает штатно: сервер гудит, кодексы на месте, новости свежие. А у вас как?",
                                 "Бәрі қалыпты: сервер жұмыс істеп тұр, кодекстер орнында, жаңалықтар жаңа. Өзіңізде қалай?"),
                               L(lang, "Спасибо, что спросили! Я в форме и готов думать вместе. Как у вас дела?",
                                 "Сұрағаныңызға рақмет! Ойлануға дайынмын. Өзіңіз қалайсыз?")])
    if case:
        topic = st.get("topic") or st.get("subject") or ""
        tail = L(lang, f"Мы с вами разбирали ситуацию{(' (' + topic + ')') if topic else ''}. Продолжим её или поговорим о другом?",
                 f"Біз жағдайыңызды талдап едік{(' (' + topic + ')') if topic else ''}. Жалғастырамыз ба, әлде басқа тақырып па?")
        chips = [L(lang, "Продолжить мою ситуацию", "Жағдайымды жалғастыру")] + chips[:3]
    elif seen > 1:
        tail = L(lang, "О чём поговорим теперь?", "Енді не туралы сөйлесеміз?")
    else:
        tail = L(lang, "Я Khalen AI — когнитивный ИИ без выдумок. Могу просто поговорить, объяснить слово, рассказать о науке, "
                       "технике и истории по Википедии, пересказать свежие новости Казахстана или разобрать правовую ситуацию "
                       "по кодексам РК. С чего начнём?",
                 "Мен Khalen AI — ойдан шығармайтын когнитивті ЖИ. Жай сөйлесе аламын, сөздің мағынасын түсіндіремін, "
                 "Уикипедия бойынша ғылым мен тарих туралы айтамын, Қазақстан жаңалықтарын жеткіземін не ҚР кодекстері "
                 "бойынша құқықтық жағдайды талдаймын. Неден бастаймыз?")
    return {"reply": f"{hello}\n\n{tail}", "cards": [], "options": chips[:4]}


# ---------------------------------------------------------------- knowledge contours
def _platform_docs() -> list[dict]:
    docs = ks.library("Khalen AI", k=8, kinds=("platform",))
    if docs:
        return docs
    path = os.path.join(HERE, "library", "khalen_ai.md")     # the library is not built yet: the same text from the repo
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return []
    out = []
    for block in re.split(r"(?m)^# ", text):
        if block.strip():
            title, _, body = block.partition("\n")
            out.append({"title": title.strip(), "text": body.strip(), "url": "https://khalen-k.com/", "site": "khalen-k.com"})
    return out


async def _safe(coro, default):
    try:
        return await asyncio.wait_for(coro, BUDGET)
    except Exception as e:  # noqa: BLE001 — one contour failing never sinks the answer
        print("brain: contour", type(e).__name__, flush=True)
        return default


async def _wiki_docs(query: str, lang: str) -> list[dict]:
    m = _SECTION.match(query.strip())
    if m:                                         # a chip «Статья: Раздел» -> that section of that article
        arts = await ks.wikipedia(m.group(1), lang, n=1)
        for a in arts:
            hit = [b for h, b in a.get("parts") or [] if h.lower() == m.group(2).lower().strip()]
            if hit:
                return [{**a, "text": hit[0], "title": f"{a['title']} — {m.group(2)}", "sections": []}]
        return arts
    return await ks.wikipedia(query, lang, n=2)


async def gather(query: str, lang: str, profile: str, word: str | None = None) -> dict:
    """Runs the contours of one profile in parallel; returns {"docs", "dict", "persona", "engine"}.
    OFFLINE_KNOWLEDGE=1: the encyclopedia, the dictionary and the persona core are local (NVMe); no web search."""
    tasks = {}
    if profile in ("wiki", "dict"):
        tasks["wiki"] = _wiki_docs(word or query, lang) if profile != "dict" else ks.wikipedia(word, lang, n=1)
    if profile == "think":
        tasks["more"] = asyncio.to_thread(ks.encyclopedia, query, lang, 3, (), False)   # strict: no loose neighbours
        tasks["persona"] = asyncio.to_thread(ks.persona, query, 3, ("persona", "post"))
    if profile == "dict":
        tasks["wkt"] = ks.wiktionary(word, lang)
    if profile == "wiki" and not ks.OFFLINE:
        from engine import web_search
        tasks["web"] = web_search.search(query, lang, k=4)
    names = list(tasks)
    vals = await asyncio.gather(*(_safe(c, None) for c in tasks.values()))
    got = dict(zip(names, vals))
    docs, seen = [], set()
    for d in (got.get("wiki") or []) + (got.get("more") or []):
        key = (d.get("title") or "").lower()
        if key and key not in seen:
            seen.add(key)
            docs.append(d)
    if profile == "wiki" and not docs and got.get("web"):
        from engine.agent import _snippet_docs
        docs = _snippet_docs(got["web"].get("results") or [])
    return {"docs": docs[:3], "dict": got.get("wkt"), "persona": got.get("persona") or [],
            "engine": (got.get("web") or {}).get("engine")}


def _licensed(cards: list[dict], docs: list[dict]) -> list[dict]:
    by_url = {d.get("url"): d for d in docs}
    for c in cards:
        lic = (by_url.get(c.get("url")) or {}).get("license")
        if lic:
            c["license"] = lic
            c["ref"] = f"{c.get('ref', '')} · {lic}"
    return cards


def _wiki_chips(docs: list[dict], query: str, lang: str) -> list[str]:
    chips = []
    for d in docs[:1]:
        for s in d.get("sections") or []:
            if len(s) <= 60 and not re.match(r"(Примечания|Литература|Ссылки|См\. также)", s):
                chips.append(f"{d['title']}: {s}")
            if len(chips) >= 3:
                break
    if len(docs) > 1:
        chips.append(L(lang, f"Расскажи о «{docs[1]['title']}»", f"«{docs[1]['title']}» туралы айт"))
    return chips[:4] or [L(lang, "Объясни проще", "Қарапайым түсіндір")]


def _dict_text(entry: dict, wiki: list[dict], query: str, lang: str) -> tuple[str, list[dict]]:
    """A dictionary answer as living speech: the core meaning, its shades, its neighbours in the language, its origin."""
    w = entry["word"]
    want_syn = re.search(r"синоним|антоним", query, re.I)
    want_ety = re.search(r"происхожд|этимолог|откуда (пошло|слово)", query, re.I)
    ms = entry.get("meanings") or []
    parts = []
    if ms:
        parts.append(L(lang, f"«{w.capitalize()}» — это прежде всего {ms[0]} [1]", f"«{w.capitalize()}» — ең алдымен {ms[0]} [1]"))
        if len(ms) > 1:
            parts.append(L(lang, "Есть и другие оттенки смысла:", "Басқа мағына реңктері де бар:") + "\n" +
                         "\n".join(f"— {m}" for m in ms[1:5]))
    if entry.get("synonyms"):
        parts.append(L(lang, "Рядом по смыслу: ", "Мағынасы жақын: ") + ", ".join(entry["synonyms"][:6]) +
                     (L(lang, "; противоположность — ", "; қарама-қарсысы — ") + ", ".join(entry["antonyms"][:3])
                      if entry.get("antonyms") else "") + ".")
    elif entry.get("antonyms") and want_syn:
        parts.append(L(lang, "Противоположность: ", "Қарама-қарсысы: ") + ", ".join(entry["antonyms"]) + ".")
    if entry.get("hypernyms") and not want_ety:
        parts.append(L(lang, f"Это частный случай более общего понятия: {entry['hypernyms'][0]}.",
                       f"Бұл жалпы ұғымның жеке түрі: {entry['hypernyms'][0]}."))
    if entry.get("etymology"):
        ety = entry["etymology"] if want_ety else synthesizer._short(entry["etymology"], 260)
        parts.append(L(lang, "Откуда слово: ", "Сөздің шығу тегі: ") + ety)
    if entry.get("phrases"):
        parts.append(L(lang, "В живой речи: ", "Тірі сөйлеуде: ") + ", ".join(f"«{x}»" for x in entry["phrases"][:4]) + ".")
    if entry.get("examples"):
        parts.append(L(lang, "Пример употребления: ", "Қолданылу мысалы: ") + synthesizer._short(entry["examples"][0], 300))
    docs = [{"title": f"{w} — {entry.get('site', 'Викисловарь')}", "url": entry["url"], "site": entry.get("site", ""),
             "license": entry.get("license")}]
    if wiki and not want_syn and not want_ety:
        intro = (wiki[0].get("intro") or wiki[0].get("text") or "").split("\n")[0]
        sent = re.split(r"(?<=[.!?])\s+", intro)
        if sent and len(sent[0]) > 30:
            parts.append(L(lang, "Шире, в энциклопедии: ", "Кеңірек, энциклопедияда: ") + " ".join(sent[:2]) + " [2]")
            docs.append(wiki[0])
    return "\n\n".join(synthesizer.plain(p) if not p.startswith("«") else p for p in parts), docs


def reflect(st: dict, query: str, lang: str, parse: dict) -> dict:
    """No fact for this in the local base and the feeds: name the boundary, offer the nearest nodes of the graph and
    reasoning by analogy from the active thread, and ask back — never a bare «ничего не найдено»."""
    from engine import memory_graph
    f = memory_graph.focus(st)
    ft = (f or {}).get("t", [""])[0] if f else ""
    extra = (parse.get("follow") or {}).get("extra", "")
    nb = ks.neighbours(" ".join(x for x in (query, extra) if x), 4, exclude=tuple((f or {}).get("t") or ()))
    lg = "kz" if lang == "kz" else "ru"
    parts = [synthesizer.MARK_REFLECT[lg],
             L(lang, "Точного факта об этом в моей локальной базе нет — здесь проходит граница того, что я знаю наверняка.",
               "Бұл туралы нақты факт менің жергілікті базамда жоқ — сенімді білетінімнің шекарасы осы.")]
    if ft and extra:
        parts.append(L(lang, f"Но мысль можно вести логикой. Связь «{ft}» и «{extra}» стоит искать в общем механизме: что "
                             f"одно даёт другому, что ограничивает и что изменится, если убрать одно из звеньев.",
                       f"Бірақ ойды логикамен жалғастыруға болады. «{ft}» мен «{extra}» байланысын ортақ механизмнен іздеу "
                       f"керек: біреуі екіншісіне не береді, нені шектейді."))
    elif ft:
        parts.append(L(lang, f"Могу рассуждать от того, что уже знаю о «{ft}»: по аналогии, через причины и следствия, "
                             "а не через выдуманные факты.",
                       f"«{ft}» туралы білетінімнен бастап пайымдай аламын: ұқсастық, себеп пен салдар арқылы."))
    if nb:
        parts.append(L(lang, "Ближе всего в базе: ", "Базада ең жақыны: ") + ", ".join(f"«{x}»" for x in nb[:3]) +
                     L(lang, " — могу зайти через них.", " — солар арқылы кіре аламын."))
    parts.append(L(lang, "Уточните, что для вас главное: определение, история, механизм или практическое применение?",
                   "Сіз үшін не маңызды: анықтама, тарих, механизм әлде практикалық қолданылуы?"))
    chips = [L(lang, f"Расскажи о «{x}»", f"«{x}» туралы айт") for x in nb[:3]]
    return {"ok": True, "reply": "\n\n".join(parts), "cards": [], "options": chips or _starter_chips(lang)[:3],
            "profile": "reflect", "reflect": True}


_FOLLOW_MODE = {"why": "why", "example": "example", "deeper": "deeper", "simpler": "simpler", "practice": "practice",
                "reverse": "reverse", "contrast": "reverse", "meaning": "meaning", "link": "link"}


async def _thread_docs(f: dict, lang: str, extra: str) -> list[dict]:
    docs, seen = [], set()
    for t in (f.get("t") or [])[:2]:
        for d in await _safe(ks.wikipedia(t, lang, n=1), []) or []:
            if d["title"] not in seen:
                seen.add(d["title"])
                docs.append(d)
    if extra:
        for d in await _safe(ks.wikipedia(extra, lang, n=1), []) or []:
            if d["title"] not in seen:
                docs.append(d)
    return docs


async def think(st: dict, text: str, lang: str, parse: dict) -> dict:
    """The non-legal answer: {"ok", "reply", "cards", "options", "ms", "profile"}; sets the dialogue thread (focus)."""
    from engine import memory_graph
    t0 = time.perf_counter()
    prof = parse["profile"]
    mood = parse.get("mood")
    mark = synthesizer.MARK["kz" if lang == "kz" else "ru"]

    def done(res: dict, titles=(), topic="", mode="explain", keep=False) -> dict:
        res["ms"] = int((time.perf_counter() - t0) * 1000)
        res.setdefault("profile", prof)
        if res.get("ok") and not res.get("reflect"):
            memory_graph.set_focus(st, list(titles), topic, prof, mode, res.get("used") or [], res.get("options") or [], keep)
        return res

    if prof == "self":
        docs = await asyncio.to_thread(_platform_docs)
        low = (text or "").lower()
        want = next((sec for rx, sec in _SELF_SECTIONS if re.search(rx, low)), "Кто такой")
        docs = sorted(docs, key=lambda d: not d.get("title", "").startswith(want))     # the asked section leads
        lead = docs[:1]
        syn = {"text": "", "body": "", "sources": []}
        if lead:
            first = " ".join(re.split(r"(?<=[.!?])\s+", lead[0]["text"])[:3])
            body = f"{first} [1]"
            syn["text"] = "\n\n".join([mark, body, L(lang, "Источники:", "Дереккөздер:") + f"\n[1] {lead[0]['title']} — {lead[0]['url']}"])
            syn["body"] = body
            syn["sources"] = [{"type": "source", "n": 1, "title": lead[0]["title"], "site": lead[0].get("site") or "khalen-k.com",
                               "url": lead[0].get("url") or "https://khalen-k.com/", "ref": f"[1] {lead[0].get('site') or ''}"}]
        chips = [c for c in (L(lang, "Как ты устроен?", "Қалай құрылғансың?"), L(lang, "Какие у тебя принципы?", "Қандай қағидаларың бар?"),
                             L(lang, "Кто тебя создал?", "Сені кім жасады?"), L(lang, "Что ты умеешь?", "Не істей аласың?"))
                 if c.lower().rstrip("?") not in low][:3]
        return done({"ok": bool(syn["body"]), "reply": syn["text"], "cards": syn["sources"], "options": chips})
    if prof == "news" or (prof in ("howto", "essay") and not ks.OFFLINE):
        from engine import agent
        ans = await agent.web_answer(text, lang, "essay" if prof == "essay" else "web")
        chips = ([L(lang, "Подробнее о главном", "Негізгісі туралы толығырақ"), L(lang, "Другие новости", "Басқа жаңалықтар")]
                 if prof == "news" else [L(lang, "Другая тема", "Басқа тақырып")])
        return done({**ans, "reply": ans.get("text", ""), "cards": ans.get("sources", []),
                     "options": chips + [L(lang, "Вопрос по закону", "Заң бойынша сұрақ")]}, mode="news")
    if prof in ("howto", "essay"):                    # offline: the local encyclopedia + the persona core
        topic = ks.topic_words(synthesizer._topic(text)) or text
        docs = await asyncio.to_thread(ks.encyclopedia, topic, lang, 3)
        pers = await asyncio.to_thread(ks.persona, topic, 2, ("persona", "post")) if prof == "essay" else []
        if docs:
            syn = await asyncio.to_thread(synthesizer.synthesize, text, docs + pers, lang, prof)
            if syn["body"]:
                return done({"ok": True, "reply": syn["text"], "cards": _licensed(syn["sources"], docs), "kind": syn["kind"],
                             "options": synthesizer.socratic("dialectic", lang)}, [d["title"] for d in docs], topic, "dialectic")
        return done(reflect(st, text, lang, parse))
    if prof == "follow":
        f = memory_graph.focus(st) or {}
        fu = parse.get("follow") or {}
        mode = _FOLLOW_MODE.get(fu.get("kind"), "deeper")
        docs = await _thread_docs(f, lang, fu.get("extra", ""))
        pers = await asyncio.to_thread(ks.persona, f"{f.get('q', '')} {fu.get('extra', '')}", 2, ("persona", "post")) \
            if mode in ("meaning", "link", "reverse") else []
        anchor = " ".join([f.get("q", "")] + list(f.get("t") or []))
        res = await asyncio.to_thread(synthesizer.compose, f.get("q") or text, docs, lang, mode, mood, pers,
                                      set(f.get("u") or []), anchor, fu.get("extra", ""))
        if not res["body"] and mode not in ("deeper", "simpler", "link") and docs:   # nothing of that kind: go deeper
            res = await asyncio.to_thread(synthesizer.compose, f.get("q") or text, docs, lang, "deeper", mood, pers,
                                          set(f.get("u") or []), anchor, fu.get("extra", ""))
        if not res["body"]:
            return done(reflect(st, text, lang, parse))
        chips = synthesizer.socratic(mode, lang, f.get("c"))
        return done({"ok": True, "reply": res["text"], "cards": _licensed(res["sources"], docs + pers), "options": chips,
                     "used": res["used"]}, f.get("t") or [], f.get("q", ""), mode, keep=True)
    got = await gather(text, lang, prof, parse.get("word"))
    if prof == "dict" and got["dict"]:
        body, docs = _dict_text(got["dict"], got["docs"], text, lang)
        cards = _licensed(synthesizer._sources(docs, set(range(len(docs))), lang)[1], docs)
        src = "\n".join(f"[{c['n']}] {c['title']} — {c['url']}" for c in cards)
        w = got["dict"]["word"]
        chips = [L(lang, f"Синонимы слова «{w}»", f"«{w}» сөзінің синонимдері"),
                 L(lang, f"Происхождение слова «{w}»", f"«{w}» сөзінің шығу тегі")] + synthesizer.socratic("explain", lang, n=2)
        titles = [w] + [d["title"] for d in got["docs"][:1]]
        return done({"ok": True, "reply": f"{mark}\n\n{body}\n\n" + L(lang, "Источники:", "Дереккөздер:") + "\n" + src,
                     "cards": cards, "options": chips[:4]}, titles[1:] or titles, w)
    docs = got["docs"]
    if not docs:
        return done(reflect(st, text, lang, parse))
    mode = "dialectic" if prof == "think" or mood in ("philosophical", "skeptic") else "explain"
    pers = got["persona"] or (await asyncio.to_thread(ks.persona, text, 2, ("persona", "post")) if mode == "dialectic" else [])
    topic = parse.get("topic") or ks.topic_words(text)
    anchor = " ".join([topic] + [d["title"] for d in docs[:2]])
    res = await asyncio.to_thread(synthesizer.compose, text, docs, lang, mode, mood, pers, set(), anchor)
    if not res["body"]:
        return done(reflect(st, text, lang, parse))
    chips = synthesizer.socratic(mode, lang, n=3)
    if mode == "explain":
        chips += _wiki_chips(docs, text, lang)[:1]
    return done({"ok": True, "reply": res["text"], "cards": _licensed(res["sources"], docs + pers), "options": chips[:4],
                 "engine": got.get("engine"), "used": res["used"]}, [d["title"] for d in docs[:2]], topic, mode)
