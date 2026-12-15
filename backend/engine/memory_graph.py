"""Predicate pipeline + episodic memory graph for /pilot-agent (no LLM, regex + lexicon only, ~1 ms per turn).

1. Multi-Agent Split — split_agents(): a compound message is cut into clauses («…, а …», «…; …», «…, но …», «… ал …»),
   each clause becomes a frame [Subject + Action (+ Modality)]; clauses without their own subject inherit the previous
   one («продавец нагрубил и не вернул деньги» = one agent, two acts). Liability is individual: every agent is
   qualified on its own.
2. Universal modalities — modalities(): «unrecorded» (said / refused only in words, on the phone, no paper),
   «documented» (a letter, a written answer, audio / video, a receipt, an act, screenshots), «aggravated» (violence or
   threats, a child, a disabled person, a group, a repeat, in public). The composition axiom of the law: anything
   unrecorded must be put on record — eOtinish / a written application / audio-video — whoever the subject is
   (fixation_steps()).
3. Episodic Case Frames — update(): the dialogue is folded into compact nodes [Subject -> Action -> Modality -> Norm]
   inside the encrypted pilot state (st["g"], ≤ 60 nodes, short keys), so a long conversation keeps its facts without
   re-reading the history; meta / emotional turns are classified (turn_kind()) and never become nodes.
The graph stores no free text of the user: only category keys, norm references and turn numbers."""
import re
import time

from engine.text import norm_text

MAX_NODES = 60

# ---------------------------------------------------------------- modalities
_UNRECORDED = re.compile(
    r"(?<!\w)(устн\w*|на словах|по телефону|словесн\w*|ауызша|телефон арқылы)|"
    r"(сказал\w*|ответил\w*|объяснил\w*|пообещал\w*|отказал\w*)(,)? что|"
    r"не (принял\w*|приняли|взял\w*|зарегистрировал\w*) (мо[её]|наше|у меня )?(заявлени|обращени|жалоб|документ)|"
    r"отказал\w* (принять|регистрировать|в регистрации)|(нет|без|не дали|не выдали) (письменн\w*|бумаг\w*|документ\w*)|"
    r"письменн\w* (ответ\w*|отказ\w*) (нет|не дали|не было)|мне так сказали|(отказали|сказали) на словах", re.I)
_DOCUMENTED = re.compile(
    r"письм(о|ом|енн)|(?<!\w)ответ\w* (пришел|пришёл|на почту|в eotinish|в егов|в egov)|отписк|аудио|диктофон|видео|"
    r"запис(ал|ь|ала)|скрин|фото|\bчек\w*|квитанц|\bакт\b|протокол|справк|договор|переписк|жазбаша|аудиожазба|бейне", re.I)
_AGGRAVATED = re.compile(
    r"удар|избил|побо|толкнул|угрож|убь(ю|ём)|покалеч|нож|оружи|ребён|ребен|несовершеннолет|детей|инвалид|беремен|"
    r"пенсионер|групп\w* (лиц|людей)|вдвоём|втроём|несколько человек|повторно|снова|опять|не первый раз|публично|"
    r"при всех|при свидетелях|в соцсет|ұрды|қорқыт|бала|мүгедек|қайтадан", re.I)


def modalities(text: str) -> list[str]:
    low = norm_text(text)
    out = []
    if _UNRECORDED.search(low):
        out.append("unrecorded")
    if _DOCUMENTED.search(low):
        out.append("documented")
    if _AGGRAVATED.search(low):
        out.append("aggravated")
    return out


def L(lang: str, ru: str, kz: str) -> str:
    return kz if lang == "kz" else ru


def fixation_steps(lang: str, subject: str | None = None) -> list[str]:
    """The axiom: whatever was said or refused only in words is put on record first — the same for every subject."""
    state = subject in ("akimat", "education", "medical", "police", "enforcement")
    first = (L(lang, "Подайте письменное обращение через eOtinish (eotinish.kz или eGov): что произошло, когда, кто и что "
                     "именно сказал или в чём отказал. Номер регистрации сохраните — с этой даты идут сроки ответа.",
               "eOtinish арқылы (eotinish.kz немесе eGov) жазбаша жолданым беріңіз: не болды, қашан, кім нақты не айтты не "
               "неден бас тартты. Тіркеу нөмірін сақтаңыз — жауап мерзімі осы күннен басталады.") if state else
             L(lang, "Изложите то же самое письменно: заявление или претензия руководителю организации в двух экземплярах, на "
                     "вашем экземпляре — отметка о принятии (дата, подпись) или отправка заказным письмом с уведомлением.",
               "Сол жайтты жазбаша баяндаңыз: ұйым басшысына екі данада өтініш не талап-арыз, сіздегі данада — қабылданғаны "
               "туралы белгі (күні, қолы) немесе хабарламасы бар тапсырыс хат."))
    return [first,
            L(lang, "Сразу запишите по памяти: дата, время, место, должность и имя (если известны), дословно — что сказали.",
              "Есте барын бірден жазыңыз: күні, уақыты, орны, лауазымы мен аты (белгілі болса), не айтылғаны — сөзбе-сөз."),
            L(lang, "Если разговор повторится — ведите аудио- или видеозапись открыто, предупредив собеседника; попросите ответ "
                    "письменно: устный отказ обжаловать нельзя, письменный — можно.",
              "Әңгіме қайталанса — әңгімелесушіні ескертіп, ашық аудио не бейнежазба жүргізіңіз; жауапты жазбаша сұраңыз: "
              "ауызша бас тартуға шағым беру мүмкін емес, жазбашаға — болады.")]


# ---------------------------------------------------------------- Multi-Agent Split
_CLAUSE = re.compile(r"\s*(?:;|,\s*а\s+|\s+а\s+(?=\w+\s+\w)|,\s*но\s+|,\s*тогда как\s+|,\s*при этом\s+|\.\s+(?=[А-ЯЁӘІҢҒҮҰҚӨҺ])|"
                     r"\s+ал\s+|,\s*бірақ\s+|\s+а ещё\s+|,\s*и ещё\s+)", re.I)


def _engine():
    import pilot_engine
    return pilot_engine


def _agent(clause: str):
    """(who-key, who-word) of a clause: the first actor mentioned, else None."""
    pe = _engine()
    low = norm_text(clause)
    for rx, subj in pe.WHO:
        m = re.search(rx, low)
        if m:
            w = m.group(1)
            w = re.sub(r"^сотрудни\w*", "сотрудник", w)
            return subj, pe.NOMINATIVE.get(w, w)
    m = re.search(r"(?<!\w)(друг(ой|ая|ие) (человек|люди|сотрудни\w*|работни\w*)|втор(ой|ая) (сотрудни\w*|работни\w*|"
                  r"человек)|басқа адам)", low)
    if m:
        return "other", m.group(1)
    return None


def split_agents(text: str) -> list[dict]:
    """[{"who": key, "word": the actor as written, "acts": [act keys], "mod": [modalities], "clause": n}] — one frame per
    distinct actor (clauses without an actor of their own extend the previous frame)."""
    pe = _engine()
    frames: list[dict] = []
    for i, cl in enumerate(c for c in _CLAUSE.split(text or "") if c and c.strip()):
        ag = _agent(cl)
        acts = pe.detect_acts(cl)
        mods = modalities(cl)
        if ag is None and frames:
            f = frames[-1]
            f["acts"] = list(dict.fromkeys(f["acts"] + acts))
            f["mod"] = list(dict.fromkeys(f["mod"] + mods))
            continue
        if ag is None:
            ag = (pe.detect(cl) or "person", "")
        if frames and frames[-1]["word"] == ag[1] and ag[1]:
            frames[-1]["acts"] = list(dict.fromkeys(frames[-1]["acts"] + acts))
            frames[-1]["mod"] = list(dict.fromkeys(frames[-1]["mod"] + mods))
            continue
        frames.append({"who": ag[0], "word": ag[1], "acts": acts, "mod": mods, "clause": i})
    return frames


def several_agents(frames: list[dict]) -> bool:
    """Two or more DIFFERENT actors, each with something they did (an act or a modality of their own)."""
    acting = [f for f in frames if f["acts"] or "unrecorded" in f["mod"]]
    return len({(f["who"], f["word"]) for f in acting}) >= 2


# ---------------------------------------------------------------- turn classifier
_META = re.compile(r"^(спасибо|благодарю|понятно|ясно|ок|хорошо|ладно|рақмет|түсінікті|жарайды)\b|"
                   r"не знаю,? (что|как)|в смятении|растерян|не понимаю|что ты умеешь|кто ты|білмеймін", re.I)
_EMO = re.compile(r"страшно|боюсь|обидно|плачу|устал\w*|нет сил|в отчаянии|паник|руки опускаются|ужасно|"
                  r"қорқамын|ренжідім|шаршадым", re.I)
_Q = re.compile(r"\?|(?<!\w)(как|какие|какой|можно ли|нужно ли|сколько|куда|где|зачем|почему|қалай|қайда|неше)(?!\w)", re.I)


def turn_kind(text: str) -> str:
    """meta | emotion | question | fact — meta and emotion turns never become graph nodes."""
    pe = _engine()
    low = norm_text(text)
    has_fact = bool(pe.detect(text) or pe.detect_act(text) or modalities(text))
    if not has_fact and _META.search(low):
        return "meta"
    if not has_fact and (_EMO.search(low) or (len(low) < 140 and pe.detect_tone(text)[0] in pe.NEG_TONES)):
        return "emotion"
    if _Q.search(low) and not pe.detect_act(text):
        return "question"
    return "fact"


# ---------------------------------------------------------------- Episodic Case Frames
def _g(st: dict) -> dict:
    g = st.get("g")
    if not isinstance(g, dict) or "n" not in g:
        g = st["g"] = {"n": [], "k": {}, "t": 0}
    return g


def update(st: dict, text: str, res: dict | None = None, kind: str | None = None) -> dict:
    """Fold one user turn into the graph. Node = [subject, action, modality, norm, episode, turn] (short strings only).
    Returns {"kind", "added", "ms"}."""
    t0 = time.perf_counter()
    g = _g(st)
    g["t"] += 1
    kind = kind or turn_kind(text)
    g["k"][kind] = g["k"].get(kind, 0) + 1
    added = 0
    if kind in ("fact", "question"):
        norms = [c.get("ref") for c in (res or {}).get("cards") or [] if c.get("type") == "norm" and c.get("ref")]
        ep = st.get("active_episode_id")
        for f in split_agents(text):
            for act in f["acts"] or ([None] if f["mod"] else []):
                node = [f["word"] or f["who"], act or "-", ",".join(f["mod"]) or "-", (norms[0] if norms else "-"), ep, g["t"]]
                if any(n[:3] == node[:3] and n[4] == ep for n in g["n"]):
                    for n in g["n"]:
                        if n[:3] == node[:3] and n[4] == ep and n[3] == "-" and node[3] != "-":
                            n[3] = node[3]
                    continue
                g["n"].append(node)
                added += 1
        if len(g["n"]) > MAX_NODES:
            g["n"] = g["n"][-MAX_NODES:]
    return {"kind": kind, "added": added, "ms": round((time.perf_counter() - t0) * 1000, 3)}


def nodes(st: dict, episode=None) -> list[dict]:
    g = st.get("g") or {}
    out = []
    for n in g.get("n", []):
        if episode is None or n[4] == episode:
            out.append({"who": n[0], "act": None if n[1] == "-" else n[1], "mod": [] if n[2] == "-" else n[2].split(","),
                        "norm": None if n[3] == "-" else n[3], "episode": n[4], "turn": n[5]})
    return out


def episode_modalities(st: dict, episode=None) -> set:
    return {m for n in nodes(st, episode) for m in n["mod"]}


# ================================================================ V3.0: dialogue continuity + subtext
# st["focus"] — the active thread of a knowledge conversation (short strings and sentence keys only, no free text):
#   {"t": [titles ≤ 3], "q": the topic words ≤ 120, "p": profile, "m": last mode, "u": used sentence keys ≤ 80,
#    "c": last chips, "n": turns on this thread}
_FOLLOW = [
    ("why", r"^(а\s+)?(почему|зачем|отчего|с чего бы|из-за чего|в чём причина|неге|не үшін)\b|^почему это так"),
    ("reverse", r"(а\s+)?если наоборот|а наоборот|обратн\w+ сторон|где (это|он|она) не работает|керісінше"),
    ("contrast", r"(раскрой|покажи|в чём|где)\s+(здесь\s+)?(главное\s+)?(контраст|противоречи\w*|конфликт)|контраст|"
                 r"противоречи|а кто (против|спорит)|возражени|қайшылық"),
    ("meaning", r"(в чём|какой)\s+(тогда\s+)?(смысл|суть)|а смысл|и что (из этого|дальше)|зачем (это|всё это)|мәні неде"),
    ("example", r"(приведи|дай|покажи|а)\s+пример|например\?|на примере|мысал"),
    ("practice", r"(с точки зрения|на) практик|а на деле|как применить|что (мне )?с этим делать|тәжірибе"),
    ("simpler", r"(объясни|скажи|расскажи)\s+(попроще|проще)|проще( говоря)?\??$|не понял|непонятно|қарапайым"),
    ("deeper", r"(раскрой|развей|углуби|продолжи)\w*\s*(мысль|тему|глубже)?|глубже|подробнее|дальше|ещё|еще|а дальше|тереңірек|толығырақ"),
    ("link", r"(причём|при чем|при чём) (тут|здесь)\s+(?P<x>.{2,60}?)\??$|(связать|связан\w*|связь) с\s+(?P<y>.{2,60}?)\??$|"
             r"а как (это|же) (насчёт|насчет|с)\s+(?P<z>.{2,60}?)\??$"),
]
_FOLLOW_RX = [(k, re.compile(rx, re.I)) for k, rx in _FOLLOW]
_TONES = [
    ("tired", r"устал|надоел|нет сил|выгор|задолбал|сил нет|шаршадым|мезі болдым"),
    ("skeptic", r"сомневаюсь|не верю|да ладно|неужели|разве\b|чушь|бред|сказки|враньё|вранье|ой ли|күмәнім"),
    ("irony", r"ну да,? конечно|ага,? конечно|ха-?ха|ахах|😏|🙃|\)\)\)|ну-ну|типа умный"),
    ("excited", r"круто|вау|огонь|обожаю|интересно!|класс!|!!|🔥|кайф|керемет"),
    ("philosophical", r"смысл (жизни|бытия|всего)|бытие|сущност|истин\w*|сознани\w*|свобод\w* воли|что есть|в чём смысл|"
                      r"почему (мы|люди|человек)|может ли (машина|ии|робот)|что важнее|добро и зло|справедливост|"
                      r"душ[аиу]\b|вечн\w*|экзистенц|мағына|болмыс"),
]
_TONES_RX = [(k, re.compile(rx, re.I)) for k, rx in _TONES]


def tone(text: str) -> str:
    """tired | skeptic | irony | excited | philosophical | neutral — the subtext that sets depth and rhythm."""
    for k, rx in _TONES_RX:
        if rx.search(text or ""):
            return k
    return "neutral"


def focus(st: dict) -> dict | None:
    f = st.get("focus")
    return f if isinstance(f, dict) and f.get("t") else None


def set_focus(st: dict, titles: list, topic: str, profile: str, mode: str, used: list, chips: list, keep: bool = False) -> None:
    old = focus(st) if keep else None
    u = ((old or {}).get("u") or []) + [x for x in used if isinstance(x, str)]
    st["focus"] = {"t": [str(t)[:120] for t in titles if t][:3] or ((old or {}).get("t") or [])[:3], "q": (topic or "")[:120],
                   "p": profile, "m": mode, "u": u[-80:], "c": [str(c)[:80] for c in chips][:5],
                   "n": ((old or {}).get("n", 0) + 1) if old else 1}


def followup(st: dict, text: str) -> dict | None:
    """A short follow-up on the active thread («Почему?», «А если наоборот?», «Причём тут роботы?») -> {"kind", "extra"}."""
    f = focus(st)
    t = (text or "").strip()
    if not f or not t or len(t.split()) > 9 or re.match(r"^.{2,120}?:\s+\S", t):   # «Статья: Раздел» is a section chip
        return None
    for k, rx in _FOLLOW_RX:
        m = rx.search(t)
        if m:
            extra = ""
            if k == "link":
                extra = next((g for g in (m.groupdict().get(x) for x in ("x", "y", "z")) if g), "").strip(" ?.!»«\"")
            return {"kind": k, "extra": extra}
    if t in (f.get("c") or []):
        return {"kind": "deeper", "extra": ""}
    return None
