"""Proactive intent router for /pilot-agent: legal (6 codes, the existing pilot engine) | essay (Референт-соавтор) | web.

route() is rules first, meaning second, and conservative: everything the legal engine already handles stays legal
(subjects, acts, consultations, an open case, quick replies, recall / reset, the APPK sub-mode, emotions and meta
turns), so the legal dialogues behave exactly as before. Only a message with no legal signal at all goes out:
  * essay / analysis / manifesto request                         -> "essay"  (research deep=True, 4–5 sources)
  * how-to / recipe / reference / news question                  -> "web"
  * otherwise a question whose rubert-tiny2 vector is clearly closer to the everyday prototypes than to the legal ones
    (margin WEB_MARGIN)                                          -> "web"
A legal question that asks for fresh court practice / recent changes gets source cards from web_search after the
legal answer (practice=True).

step() is synchronous (the router runs it in the thread pool); the web part runs on the server's event loop through
anyio.from_thread, so Single-Flight and the cache are shared by all requests."""
import asyncio
import re
import time

import pilot_engine as pe
from engine import memory_graph, synthesizer, web_search

WEB_BUDGET = 25.0               # s for search + pages + synthesis
WEB_MARGIN = 0.06
_LEGAL = re.compile(r"закон|кодекс|стать[яиюей]\b|ст\.\s?\d|\bсуд\w*|штраф|права?\b|прав(а|ом|у) |иск\b|исков|жалоб|заявлени|"
                    r"претензи|договор|наследств|алимент|развод|увол|зарплат|полиц|акимат|госорган|адвокат|юрист|нотариус|"
                    r"налог|пособи|пенси|льгот|ипотек|кредит|долг|коллектор|арест|протокол|апелляц|eotinish|егов|egov|"
                    r"заң|бап\b|сот\b|құқ|айыппұл|шағым|өтініш|шарт\b", re.I)
_WEB = re.compile(r"(?<!\w)(что такое|кто так(ой|ая|ие)|кто был|когда (был|была|было|появил|основан)|где находится|"
                  r"сколько (стоит|длится|весит|лет|калорий|времени)|чем отличается|почему небо|как называется|расскажи (о|об|про)|"
                  r"найди|подскажи (рецепт|фильм|книгу|место)|погод|рецепт|приготов|испеч|история (города|страны)|"
                  r"бұл не|деген не|кім болған|қалай дайындау|что нового|что слышно|что пишут|что известно о|последние "
                  r"(события|новости)|не жаңалық)", re.I)
_ASK = re.compile(r"\?|(?<!\w)(как|какой|какая|какие|что|кто|где|когда|сколько|почему|зачем|расскажи|найди|подскажи|"
                  r"объясни|посоветуй|қалай|не\b|кім|қайда|қашан)", re.I)
_PRACTICE = re.compile(r"судебн\w* практик|практик\w* (суд|по (делу|делам|стать))|свеж\w* (решени|практик|изменени)|"
                       r"последн\w* (изменени|поправк|решени)|нов\w* поправк|сот тәжірибе", re.I)

PROTO = {
    "legal": ["нарушили мои права, куда жаловаться", "что мне грозит по закону", "как подать иск в суд",
              "меня обманули и не вернули деньги", "незаконно оштрафовали", "на работе не платят зарплату"],
    "web": ["как приготовить вкусный ужин", "какая погода будет завтра", "расскажи историю города", "что такое фотосинтез",
            "куда поехать отдохнуть летом", "как ухаживать за комнатными растениями"],
}
_proto_vecs = None


def _protos():
    global _proto_vecs
    if _proto_vecs is None:
        from engine import embedder
        _proto_vecs = {k: embedder.embed(v) for k, v in PROTO.items()}
    return _proto_vecs


def _semantic_web(text: str) -> float | None:
    """max-cos(web prototypes) − max-cos(legal prototypes), or None without the model."""
    try:
        from engine import embedder
        if not embedder.available():
            return None
        v = embedder.embed([text])[0]
        p = _protos()
        return float((p["web"] @ v).max() - (p["legal"] @ v).max())
    except Exception:  # noqa: BLE001 — routing falls back to the rules
        return None


def route(st: dict, text: str) -> dict:
    t = (text or "").strip()
    low = pe.norm_text(t)
    lang = st.get("lang", "ru")
    legal = {"mode": "legal", "practice": bool(_PRACTICE.search(low)), "why": "legal"}
    if not t or st.get("mode") == "appk":
        return {**legal, "why": "appk" if t else "empty"}
    if synthesizer._MANIFESTO.search(t) or synthesizer._ESSAY.search(t):
        return {"mode": "essay", "practice": False, "why": "essay"}
    if (pe._RECALL.search(low) or pe._RESET.search(t) or pe._EXIT.match(t) or pe._RESTART.match(t)
            or pe.offer_by_text(t, lang) or pe.detect(t) or pe.detect_act(t) or pe.consult_intent(t)
            or _LEGAL.search(low) or pe._PROBLEM.search(low)):
        return legal
    if pe._has_case(st) and (len(t) <= 40 or pe._YES.match(t) or pe._NO.match(t) or pe._NEXT.search(t)):
        return {**legal, "why": "case"}
    if st.get("stage") in ("asked", "oral", "clarify"):
        return {**legal, "why": "stage"}
    if memory_graph.turn_kind(t) in ("meta", "emotion"):
        return {**legal, "why": "meta"}
    if _WEB.search(low) or synthesizer._HOWTO.search(t) or synthesizer._NEWS.search(t):
        return {"mode": "web", "practice": False, "why": "rules"}
    if _ASK.search(low) and len(t.split()) >= 3:
        gap = _semantic_web(t)
        if gap is not None and gap >= WEB_MARGIN:
            return {"mode": "web", "practice": False, "why": f"semantic:{gap:.2f}"}
    return legal


# ---------------------------------------------------------------- the async web part
def _snippet_docs(results: list[dict]) -> list[dict]:
    from urllib.parse import urlsplit
    return [{"title": r["title"], "url": r["url"], "site": (urlsplit(r["url"]).hostname or "").removeprefix("www."),
             "text": r.get("snippet") or ""} for r in results if r.get("snippet")]


async def web_answer(query: str, lang: str, mode: str) -> dict:
    """{"ok", "kind", "text", "sources", "engine", "cached", "ms"} — never raises on network trouble."""
    t0 = time.perf_counter()
    deep = mode == "essay"
    try:
        res = await asyncio.wait_for(web_search.research(query, lang, pages=5 if deep else 3, deep=deep), WEB_BUDGET)
    except (asyncio.TimeoutError, OSError):
        res = {"docs": [], "results": [], "engine": None, "cached": False}
    docs = res["docs"] or _snippet_docs(res["results"])
    if not docs:
        return {"ok": False, "engine": res.get("engine"), "ms": int((time.perf_counter() - t0) * 1000)}
    kind = synthesizer.profile(query)
    if mode == "web" and kind in ("essay", "manifesto"):
        kind = "reference"
    syn = await asyncio.to_thread(synthesizer.synthesize, query, docs, lang, kind)
    if not syn["body"] and res["docs"] and _snippet_docs(res["results"]):     # pages unusable -> the engine's own snippets
        syn = await asyncio.to_thread(synthesizer.synthesize, query, _snippet_docs(res["results"]), lang, kind)
    return {"ok": bool(syn["body"]), "kind": syn["kind"], "text": syn["text"], "sources": syn["sources"],
            "engine": res.get("engine"), "cached": res.get("cached"), "ms": int((time.perf_counter() - t0) * 1000)}


def _run(fn, *args):
    """Run a coroutine function from the endpoint's worker thread on the server loop (shared Single-Flight + cache);
    outside the server (tests, scripts) on a fresh loop."""
    try:
        import anyio.from_thread
        return anyio.from_thread.run(fn, *args)
    except (ImportError, RuntimeError):
        return asyncio.run(fn(*args))


def _web_turn(st: dict, t: str, lang: str, mode: str) -> dict:
    st["history"].append({"r": "u", "t": t, "ts": int(time.time())})
    ans = _run(web_answer, t, lang, mode)
    memory_graph.update(st, t, None, kind="web")
    other = pe.L(lang, "Вопрос по закону", "Заң бойынша сұрақ")
    if not ans.get("ok"):
        return pe._say(st, pe.L(lang, "Не получилось сейчас собрать ответ по открытым источникам — поиск не ответил или страницы "
                                      "недоступны. Попробуйте переформулировать или спросите чуть позже. По законам РК я отвечаю "
                                      "без интернета — расскажите, если вопрос юридический.",
                                "Қазір ашық дереккөздер бойынша жауап жинай алмадым — іздеу жауап бермеді не беттер қолжетімсіз. "
                                "Басқаша сұрап көріңіз не сәл кейінірек. ҚР заңдары бойынша интернетсіз жауап беремін."),
                        None, [other])
    if ans["kind"] in ("essay", "manifesto"):
        intro = pe.L(lang, "Готов каркас по открытым источникам — каждая мысль со ссылкой [n] на источник ниже. Это опора для вашего "
                           "текста: проверьте цитаты и допишите своими словами.",
                     "Ашық дереккөздер бойынша қаңқа дайын — әр ой төмендегі дереккөзге [n] сілтемемен. Бұл сіздің мәтініңізге "
                     "тірек: дәйексөздерді тексеріп, өз сөзіңізбен толықтырыңыз.")
        draft = {"kind": ans["kind"], "text": ans["text"], "articles": []}
        return pe._say(st, intro, ans["sources"], [pe.L(lang, "Другая тема", "Басқа тақырып"), other], draft)
    return pe._say(st, ans["text"], ans["sources"], [other])


def _brain_turn(st: dict, t: str, lang: str, parse: dict) -> dict:
    from engine import brain
    st["history"].append({"r": "u", "t": t, "ts": int(time.time())})
    memory_graph.update(st, t, None, kind=parse["profile"])
    if parse["profile"] == "chat":
        ans = brain.dialogue(st, t, lang)
        return pe._say(st, ans["reply"], None, ans["options"])
    ans = _run(brain.think, st, t, lang, parse)
    other = pe.L(lang, "Вопрос по закону", "Заң бойынша сұрақ")
    print("brain:", parse["profile"], "ok" if ans.get("ok") else "empty", ans.get("ms"), "ms", flush=True)
    if not ans.get("ok"):
        return pe._say(st, pe.L(lang, "По открытым источникам (Википедия, Викисловарь, новостные ленты) не нашлось надёжного ответа — "
                                      "а выдумывать я не буду. Попробуйте переформулировать: назовите предмет точнее или одним-двумя "
                                      "ключевыми словами.",
                                "Ашық дереккөздерден (Уикипедия, Уикисөздік, жаңалық арналары) сенімді жауап табылмады — ал ойдан "
                                "шығармаймын. Басқаша сұрап көріңіз: тақырыпты нақтырақ не бір-екі кілт сөзбен атаңыз."),
                        None, [other])
    if ans.get("kind") in ("essay", "manifesto"):
        intro = pe.L(lang, "Готов каркас по открытым источникам — каждая мысль со ссылкой [n] на источник ниже. Это опора для вашего "
                           "текста: проверьте цитаты и допишите своими словами.",
                     "Ашық дереккөздер бойынша қаңқа дайын — әр ой төмендегі дереккөзге [n] сілтемемен. Бұл сіздің мәтініңізге "
                     "тірек: дәйексөздерді тексеріп, өз сөзіңізбен толықтырыңыз.")
        draft = {"kind": ans["kind"], "text": ans["reply"], "articles": []}
        return pe._say(st, intro, ans["cards"], [pe.L(lang, "Другая тема", "Басқа тақырып"), other], draft)
    opts = list(dict.fromkeys(ans.get("options") or []))
    if other not in opts and parse["profile"] != "self":
        opts.append(other)
    return pe._say(st, ans["reply"], ans["cards"], opts[:5])


def _norm_miss(res: dict) -> bool:
    return not (res.get("cards") or [])


def _attach_definition(st: dict, t: str, lang: str, res: dict, parse: dict) -> dict:
    """A legal-sounding «что такое …» the codes could not answer: an encyclopedic definition with its source card."""
    from engine import brain
    ans = _run(brain.think, st, t, lang, {**parse, "profile": "wiki"})
    if not ans.get("ok") or not st["history"] or st["history"][-1].get("r") != "a":
        return res
    msg = st["history"][-1]
    msg["t"] = res["reply"] = ans["reply"]
    msg["c"] = res["cards"] = ans["cards"]
    msg["o"] = res["options"] = ans.get("options") or res.get("options")
    return res


def _attach_practice(st: dict, t: str, lang: str, res: dict) -> dict:
    """A legal answer + fresh practice / changes from open sources as source cards (the legal reply itself unchanged)."""
    ans = _run(web_answer, t + pe.L(lang, " Казахстан", " Қазақстан"), lang, "web")
    if not ans.get("ok") or not st["history"] or st["history"][-1].get("r") != "a":
        return res
    add = "\n\n" + pe.L(lang, "Свежая практика и изменения из открытых источников (не норма закона — сверяйте с Әділет):",
                        "Ашық дереккөздерден жаңа тәжірибе мен өзгерістер (заң нормасы емес — Әділетпен салыстырыңыз):") + \
        "\n" + "\n".join(f"• [{c['n']}] {c['title']}" for c in ans["sources"][:3])
    msg = st["history"][-1]
    msg["t"] += add
    msg["c"] = (msg.get("c") or []) + ans["sources"][:3]
    res["reply"] += add
    res["cards"] = list(res.get("cards") or []) + ans["sources"][:3]
    return res


def step(st: dict, text: str, lang: str | None = None) -> dict:
    """The /api/pilot/step turn: same contract as pilot_engine.step ({"reply", "cards", "options", "draft"})."""
    if lang in ("ru", "kz"):
        st["lang"] = lang
    t = (text or "").strip()
    fresh = st.get("v", 1) >= 4 and "episodes" in st          # old sessions migrate inside pilot_engine first
    if not (t and fresh):
        return pe.step(st, t, lang)
    from engine import brain                                   # V2.1: one pipeline (dialogue / knowledge / news / legal)
    parse = brain.understand(st, t)
    st["profile"] = parse["profile"]
    if parse["profile"] == "legal":
        res = pe.step(st, t, lang)
        if parse.get("practice"):
            return _attach_practice(st, t, st["lang"], res)
        return _attach_definition(st, t, st["lang"], res, parse) if parse.get("define") and _norm_miss(res) else res
    return _brain_turn(st, t, st["lang"], parse)
