"""Local APPC analyzer for /api/lawyer/analyze and /api/lawyer/analyze-stream (AI_ENGINE=local) — no Gemini, no network.

The same contract as gemini.analyze(): {"status": "in_scope"|"out_of_scope", "area", "model", "models", "result"},
where `result` has exactly the Gemini result schema (subject, demand_matrix, checks, classification, analysis,
articles, draft_document); app.py then runs it through legal_output.finalize() + render_text() as before — the
Zero-PII pass, adilet link validation and the Art. 21 (Law No. 230-VIII) marking do not depend on the engine.

Pipeline (the SSE steps stay real):
  extract  — dates (meta first, else the texts), the applicant's demands (pilot_appk.extract_demands), the answer's
             paragraphs and signals (refusal, letter, act, appeal, hearing, extension, formal, citation, redirect);
  qualify  — the demand ↔ paragraph matrix on rubert-tiny2 INT8 embeddings (cosine, rescaled) + BM25 over pymorphy3
             lemmas (instead of TF-IDF over stems); the APPC violation graph of pilot_appk.analyze (art. 76 term on
             the RK working-day calendar, 12 violation nodes) -> the 7 checks, the articles, the analysis, and the
             Clause Graph draft (complaint / SMAS claim) or a first application.
Without the model files it still works on TF-IDF (pilot_appk.check_demands): model «local-tfidf».
Scope: conservative — only an obvious criminal-procedure matter is «out_of_scope» (area «criminal»)."""
import asyncio
import datetime as dt
import re

import legal_output as lo
import pilot_appk as ap
from engine import embedder
from engine.text import lemmas

APPC = "Административный процедурно-процессуальный кодекс Республики Казахстан"
APPC_KZ = "Қазақстан Республикасының Әкімшілік рәсімдік-процестік кодексі"
SEM_LO, SEM_HI = 0.45, 0.85          # rubert-tiny2 CLS cosine: unrelated ≈ 0.4–0.5, the same point ≈ 0.8+
W_SEM, W_LEX = 0.7, 0.3
OK_AT, PARTIAL_AT = 0.50, 0.30
_CRIMINAL_CASE = re.compile(r"уголовн\w*\s+дел|следовател|досудебн\w*\s+расследован|\bЕРДР\b|\bУПК\b|"
                            r"қылмыстық\s+іс|тергеуші|сотқа дейінгі тергеп", re.I)
_ADMIN_BODY = re.compile(r"акимат|әкімдік|министерств|департамент|управлени\w|госорган|государственн\w*\s+орган|"
                         r"комитет|инспекци|\bЦОН\b|eotinish|административн\w*\s+(акт|процедур)", re.I)
# refusals pilot_appk.RX["refusal"] misses («Оснований для выдачи справки не имеется», «не может быть выдана»)
_REFUSAL_EXTRA = re.compile(r"оснований\s+(?:\S+\s+){0,4}не\s+имеется|не\s+имеется\s+(?:\S+\s+){0,2}оснований|"
                            r"не\s+может\s+быть\s+(?:выдан|предоставлен|удовлетворен|рассмотрен)\w*|"
                            r"невозможно\s+(?:выдать|предоставить|удовлетворить)|негіз\w*\s+жоқ", re.I)
_TEMPLATE_NOTE = re.compile(r"^(Сформировано автоматически \(Закон РК № 230-VIII\)|Автоматты түрде құрылды \(ҚР № 230-VIII|"
                            r"Проект собран автоматически по шаблонам без ИИ|Жоба ЖИ-сыз үлгілер бойынша).*$", re.M)


def _l(lang: str) -> str:
    return "kz" if lang in ("kk", "kz") else "ru"


def L(lang, ru, kz):
    return kz if _l(lang) == "kz" else ru


def models() -> list[str]:
    return [embedder.MODEL_NAME if embedder.available() else "local-tfidf"]


MODELS = models()


def enabled() -> bool:
    return True                                   # TF-IDF fallback: the local engine never «has no key»


def warm() -> None:
    from engine.text import warm as warm_text
    warm_text()
    if embedder.available():
        embedder.warm()


# ---------------------------------------------------------------- extract
def scope(application: str, response: str) -> str | None:
    text = f"{application}\n{response}"
    n = len(_CRIMINAL_CASE.findall(text))
    if n >= 2 or (n == 1 and not _ADMIN_BODY.search(text)):
        return "criminal"
    return None


def _iso(s: str):
    try:
        return dt.date.fromisoformat((s or "").strip()[:10])
    except ValueError:
        return None


def _date(meta_value: str, text: str, latest: bool):
    d = _iso(meta_value)
    if d:
        return d
    found = [x for x in ap.find_dates(text or "") if x <= ap.today()]
    return (max(found) if latest else min(found)) if found else None


def extract(application: str, response: str, meta: dict) -> dict:
    d_app = _date(meta.get("appeal_date", ""), application, latest=False)
    d_ans = _date(meta.get("response_date", ""), response, latest=True) if response else None
    sig = ap.answer_signals(response) if response else {}
    if response and not sig.get("refusal") and _REFUSAL_EXTRA.search(response):
        sig["refusal"] = True
        sig["form"] = "letter" if sig.get("letter") and not sig.get("act") else sig.get("form")
    facts = ap._facts()
    facts.update(application=application or None, answer=response or None, no_answer=not response,
                 date_app=d_app.isoformat() if d_app else None, date_answer=d_ans.isoformat() if d_ans else None,
                 hearing="yes" if sig.get("hearing") else None,
                 doc_kind="lawsuit" if meta.get("target_type") == "smas" else "complaint")
    return {"facts": facts, "signals": sig, "demands": ap.extract_demands(application) if application else [],
            "paragraphs": ap.split_paragraphs(response) if response else []}


# ---------------------------------------------------------------- qualify: the demand ↔ answer matrix
def demand_matrix(application: str, response: str, demands: list[str], paras: list[str]) -> list[dict]:
    """The same items as pilot_appk.check_demands ({req, status ok|partial|ignored, score, match}) + «sem»."""
    if not demands or not paras:
        return []
    if not embedder.available():
        return ap.check_demands(application, response)
    vecs = embedder.embed(demands + paras)
    sem = vecs[:len(demands)] @ vecs[len(demands):].T
    bm = ap.BM25([lemmas(p) for p in paras])
    out = []
    for i, d in enumerate(demands):
        bms = bm.scores(lemmas(d))
        top = max(bms) or 1.0
        comb = [W_SEM * min(1.0, max(0.0, (float(sem[i][j]) - SEM_LO) / (SEM_HI - SEM_LO)))
                + W_LEX * (b / top) * min(1.0, top / 4) for j, b in enumerate(bms)]
        j = max(range(len(paras)), key=lambda k: comb[k])
        s = comb[j]
        status = "ok" if s >= OK_AT else ("partial" if s >= PARTIAL_AT else "ignored")
        if status == "ok" and _is_bare_refusal(paras[j]):
            status = "partial"                     # a refusal with no legal reasoning is a brush-off, not an answer
        out.append({"req": d, "status": status, "score": round(s, 3), "sem": round(float(sem[i][j]), 3),
                    "match": paras[j][:240] if status != "ignored" else ""})
    return out


def _is_bare_refusal(para: str) -> bool:
    return bool((ap.RX["refusal"].search(para) or _REFUSAL_EXTRA.search(para)) and not ap.RX["citation"].search(para))


_VERDICT = {"ok": "answered", "partial": "formal", "ignored": "ignored"}


def _checks(an: dict, x: dict, target: str, lang: str) -> list[dict]:
    found, notes, sig = an["found"], an["notes"], x["signals"]
    facts = x["facts"]

    def note(*codes):
        return " ".join(notes[c] for c in codes if c in found)

    def item(check, status, finding):
        return {"check": check, "status": status, "finding": finding}

    res = []
    if "redirect" in found:
        res.append(item("competence", "risk", note("redirect")))
    else:
        res.append(item("competence", "insufficient_data", L(
            lang, "Полномочия органа и подписанта автоматически не проверяются: сверьте, что ответ подписан руководителем "
                  "или уполномоченным лицом и что вопрос относится к компетенции органа (ст. 65 АППК РК).",
            "Органның және қол қоюшының өкілеттігі автоматты түрде тексерілмейді: жауапқа басшы немесе уәкілетті адам қол "
            "қойғанын және мәселе органның құзыретіне жататынын тексеріңіз (ҚР ӘРПК 65-бап).")))
    if {"silence", "overdue"} & set(found):
        res.append(item("deadlines", "violation", note("silence", "overdue")))
    elif "extension" in found:
        res.append(item("deadlines", "risk", note("extension")))
    elif an.get("deadline") and facts.get("date_answer"):
        res.append(item("deadlines", "ok", L(
            lang, f"Ответ от {ap.fmt(facts['date_answer'])} дан в срок до {ap.fmt(an['deadline'])} (15 рабочих дней, ст. 76).",
            f"{ap.fmt(facts['date_answer'])} жауап {ap.fmt(an['deadline'])} дейінгі мерзімде берілген (15 жұмыс күні, 76-бап).")))
    elif an.get("deadline") and facts.get("no_answer"):
        res.append(item("deadlines", "ok", L(lang, f"Срок ответа по ст. 76 ещё не истёк: до {ap.fmt(an['deadline'])}.",
                                             f"76-бап бойынша жауап мерзімі әлі өтпеген: {ap.fmt(an['deadline'])} дейін.")))
    else:
        res.append(item("deadlines", "insufficient_data", L(
            lang, "Нет даты обращения или ответа — срок по ст. 76 (15 рабочих дней) не рассчитан. Укажите даты.",
            "Жолданым немесе жауап күні жоқ — 76-бап бойынша мерзім есептелмеді. Күндерді көрсетіңіз.")))
    if "no_hearing" in found:
        res.append(item("hearing", "violation", note("no_hearing")))
    elif "maybe_hearing" in found:
        res.append(item("hearing", "risk", note("maybe_hearing")))
    elif sig.get("refusal"):
        res.append(item("hearing", "ok", L(lang, "В ответе упомянуто заслушивание / предварительное решение (ст. 73).",
                                           "Жауапта тыңдау / алдын ала шешім айтылған (73-бап).")))
    else:
        res.append(item("hearing", "not_applicable", L(lang, "Отказа в ответе не выявлено — заслушивание по ст. 73 не требовалось.",
                                                       "Жауапта бас тарту анықталмады — 73-бап бойынша тыңдау талап етілмеген.")))
    viol = [c for c in ("letter", "no_reason", "ignored") if c in found]
    risk = [c for c in ("no_appeal", "partial", "formal") if c in found]
    if viol:
        res.append(item("act_requisites", "violation", note(*viol, *risk)))
    elif risk:
        res.append(item("act_requisites", "risk", note(*risk)))
    elif facts.get("no_answer"):
        res.append(item("act_requisites", "not_applicable", L(lang, "Ответа нет — реквизиты акта оценить нельзя.",
                                                              "Жауап жоқ — актінің деректемелерін бағалау мүмкін емес.")))
    else:
        res.append(item("act_requisites", "ok", L(lang, "Явных нарушений формы и мотивировки (ст. 79–80) не найдено.",
                                                  "Нысан мен уәждің (79–80-баптар) айқын бұзушылықтары табылмады.")))
    if target == "smas":
        res.append(item("jurisdiction", "insufficient_data", L(
            lang, "Иск подаётся в специализированный межрайонный административный суд (ст. 102) — проверьте суд по месту "
                  "нахождения ответчика.", "Талап мамандандырылған ауданаралық әкімшілік сотқа беріледі (102-бап) — жауапкердің "
                  "орналасқан жері бойынша сотты тексеріңіз.")))
        res.append(item("pretrial", "risk", L(
            lang, "По ст. 91 ч. 5 в суд обращаются после досудебного обжалования, если закон не предусматривает иное: "
                  "приложите жалобу и решение по ней.", "91-баптың 5-бөлігі бойынша, заңда өзгеше көзделмесе, сотқа сотқа "
                  "дейінгі шағымнан кейін жүгінеді: шағымды және ол бойынша шешімді қоса беріңіз.")))
    else:
        res.append(item("jurisdiction", "not_applicable", L(lang, "Жалоба подаётся в вышестоящий орган через орган, давший ответ (ст. 91 ч. 4).",
                                                            "Шағым жауап берген орган арқылы жоғары тұрған органға беріледі (91-бап 4-бөлік).")))
        res.append(item("pretrial", "ok" if target == "complaint" else "not_applicable", L(
            lang, "Жалоба в вышестоящий орган — это и есть досудебный порядок (ст. 91–93, 100).",
            "Жоғары тұрған органға шағым — сотқа дейінгі тәртіптің өзі (91–93, 100-баптар).")))
    res.append(item("wording_risk", "ok", L(
        lang, "Проект собран из проверенных формулировок без обвинений; всё, что вы допишете сами, проверьте на точность.",
        "Жоба айыптаусыз тексерілген тұжырымдардан құрылды; өзіңіз қосқанның бәрін дәлдікке тексеріңіз.")))
    return res


def _articles(an: dict, lang: str) -> list[dict]:
    act = L(lang, APPC, APPC_KZ)
    out = []
    for code in an["found"]:
        title_ru, title_kz, nums, _sev = ap.V[code]
        out.append({"act_name": act, "article": L(lang, "ст. ", "") + ", ".join(str(n) for n in nums) + L(lang, "", "-баптар"),
                    "violation_reason": f"{L(lang, title_ru, title_kz)}. {an['notes'][code]}", "adilet_url": ""})
    if not out:
        out.append({"act_name": act, "article": L(lang, "ст. 79, 80", "79, 80-баптар"), "violation_reason": L(
            lang, "Явных процедурных нарушений не найдено; общие требования: акт должен быть законным, обоснованным и "
                  "разрешать все вопросы обращения.",
            "Айқын рәсімдік бұзушылықтар табылмады; жалпы талаптар: акт заңды, негізделген болуы және жолданымның барлық "
            "мәселелерін шешуі тиіс."), "adilet_url": ""})
    return out


def _first_application(x: dict, meta: dict, lang: str) -> str:
    demands = x["demands"] or [s for s in ap.split_sentences(x["facts"].get("application") or "") if len(s) > 20][:5]
    lines = [L(lang, f"В {meta.get('authority') or '[наименование государственного органа]'}",
               f"{meta.get('authority') or '[мемлекеттік органның атауы]'}"),
             L(lang, "от [Ф.И.О., адрес, контакты — впишите сами, сервис их не хранит]",
               "[Т.А.Ә., мекенжай, байланыс — өзіңіз жазыңыз, сервис оларды сақтамайды]"), "",
             L(lang, "ОБРАЩЕНИЕ (заявление)", "ЖОЛДАНЫМ (өтініш)"), ""]
    lines += [f"{i}. {d}" for i, d in enumerate(demands or [L(lang, "[изложите суть просьбы]", "[өтініштің мәнін жазыңыз]")], 1)]
    lines += ["", L(lang, "Прошу рассмотреть обращение в срок 15 рабочих дней (ст. 76 АППК РК); если планируется отказ — "
                          "заранее уведомить меня о предварительном решении и заслушать (ст. 73); по результату принять "
                          "административный акт в письменной форме с обоснованием и порядком обжалования (ст. 78–80).",
                    "Жолданымды 15 жұмыс күні ішінде қарауды (ҚР ӘРПК 76-бап); бас тарту жоспарланса — алдын ала шешім "
                    "туралы хабарлап, тыңдауды (73-бап); нәтижесі бойынша негіздемесі мен шағымдану тәртібі көрсетілген "
                    "жазбаша әкімшілік акт қабылдауды сұраймын (78–80-баптар)."), "",
              L(lang, "Приложения: [документы]", "Қосымшалар: [құжаттар]")]
    return "\n".join(lines)


def _missing(x: dict, meta: dict, lang: str) -> list[str]:
    """The facts a precise conclusion needs and the user did not give."""
    f, out = x["facts"], []
    if not f.get("application"):
        out.append(L(lang, "текст первичного обращения (что именно вы просили) — без него нельзя сравнить требования с ответом",
                     "бастапқы жолданымның мәтіні (нақты не сұрадыңыз) — онсыз талаптарды жауаппен салыстыру мүмкін емес"))
    elif not x["demands"]:
        out.append(L(lang, "чёткие требования в обращении («прошу …») — в тексте не найдено ни одного требования",
                     "жолданымдағы нақты талаптар («сұраймын …») — мәтінде бірде-бір талап табылмады"))
    if not f.get("date_app"):
        out.append(L(lang, "дата подачи (регистрации) обращения — от неё считается срок 15 рабочих дней (ст. 76 АППК РК)",
                     "жолданымның берілген (тіркелген) күні — 15 жұмыс күні мерзімі осыдан есептеледі (ӘРПК 76-бап)"))
    if f.get("answer") and not f.get("date_answer"):
        out.append(L(lang, "дата ответа органа (по штампу, исходящему номеру или уведомлению eOtinish)",
                     "органның жауап берген күні (мөртабан, шығыс нөмірі не eOtinish хабарламасы бойынша)"))
    return out


def _analysis(an: dict, x: dict, matrix: list[dict], lang: str, oc: str = "violations", checks=()) -> str:
    """The legal analysis shaped by the real outcome: the violations found / an honest «no brush-off» assessment /
    what is missing and which procedural risks remain."""
    parts = []
    n = {s: sum(1 for m in matrix if m["status"] == s) for s in ("ok", "partial", "ignored")}
    if oc == "clean":
        dl = next((c["finding"] for c in checks if c["check"] == "deadlines"), "")
        parts.append(L(lang, "Признаков отписки не выявлено.", "Формальды жауап белгілері анықталмады."))
        if matrix:
            parts.append(L(lang, f"Орган ответил по существу всех заявленных требований ({n['ok']} из {len(matrix)}): каждому "
                                 "требованию соответствует содержательный абзац ответа.",
                           f"Орган барлық талаптарға мәні бойынша жауап берді ({len(matrix)} ішінен {n['ok']})."))
        parts.append(L(lang, f"Сроки соблюдены: {dl}" if dl else "Сроки соблюдены (ст. 76 АППК РК).",
                       f"Мерзімдер сақталған: {dl}" if dl else "Мерзімдер сақталған (ӘРПК 76-бап)."))
        parts.append(L(lang, "Формальные требования к ответу (форма, мотивировка, ст. 79–80 АППК РК) нарушенными не выглядят.",
                       "Жауапқа қойылатын формальды талаптар (нысан, уәж, ӘРПК 79–80-баптар) бұзылмаған."))
        parts.append(L(lang, "Вывод: формальных оснований для отмены ответа по АППК РК нет; жалоба в текущем виде с высокой "
                             "вероятностью приведёт к отказу. Если вы не согласны с самим решением, это спор о его законности "
                             "по существу — опишите, с чем именно не согласны.",
                       "Қорытынды: ӘРПК бойынша жауапты жоюға формальды негіз жоқ; қазіргі түрдегі шағым бас тартуға "
                       "әкелуі ықтимал. Шешімнің мәнімен келіспесеңіз — нақты немен келіспейтініңізді сипаттаңыз."))
    elif oc == "insufficient":
        parts.append(L(lang, "Явных нарушений по имеющимся данным не найдено, но точный вывод сделать нельзя.",
                       "Бар деректер бойынша айқын бұзушылық табылмады, бірақ нақты қорытынды жасау мүмкін емес."))
        for c in checks:
            if c["check"] in ("deadlines", "hearing", "act_requisites") and c["status"] in ("risk", "insufficient_data"):
                parts.append(f"— {c['finding']}")
    else:
        parts.append(L(lang, f"Выявлено процедурных нарушений и рисков: {len(an['found'])}.",
                       f"Анықталған рәсімдік бұзушылықтар мен тәуекелдер: {len(an['found'])}.") if an["found"] else
                     L(lang, "Ответ формально не закрывает заявленные требования.", "Жауап талаптарды формальды түрде жаппайды."))
        for code in an["found"]:
            parts.append(f"— {L(lang, ap.V[code][0], ap.V[code][1])}: {an['notes'][code]}")
    if matrix and oc != "clean":
        parts.append(L(lang, f"Требования обращения: {len(matrix)}; отвечено по существу — {n['ok']}, формально/неполно — "
                             f"{n['partial']}, без ответа — {n['ignored']} (смысловое сравнение текста требования и абзацев ответа).",
                       f"Жолданым талаптары: {len(matrix)}; мәні бойынша жауап — {n['ok']}, формальды/толық емес — {n['partial']}, "
                       f"жауапсыз — {n['ignored']} (талап пен жауап абзацтарының мағыналық салыстыруы)."))
    if oc == "violations":
        for d in an["deadlines"]:
            parts.append(f"{d['label']}" + (f": {d['date']}" if d.get("date") else "") + (f" ({d['note']})" if d.get("note") else ""))
    parts.append(L(lang, "Разбор выполнен локальным движком Khalen AI на сервере (правила АППК РК + модель смыслового сравнения "
                         "rubert-tiny2), без облачных сервисов. Это справка, не юридическая консультация.",
                   "Талдауды Khalen AI жергілікті қозғалтқышы серверде жасады (ҚР ӘРПК ережелері + rubert-tiny2 мағыналық "
                   "салыстыру моделі), бұлтты сервистерсіз. Бұл анықтама, заң кеңесі емес."))
    return "\n".join(parts)


def qualify(x: dict, meta: dict, lang: str) -> dict:
    facts, target = x["facts"], meta.get("target_type") or "complaint"
    app, ans = facts.get("application") or "", facts.get("answer") or ""
    matrix = demand_matrix(app, ans, x["demands"], x["paragraphs"]) if (app and ans) else []
    an = ap.analyze(facts, _l(lang), checks=matrix, signals=x["signals"] if ans else None)
    silence = "silence" in an["found"]          # no answer and the art. 76 term is over: a complaint on inaction
    if matrix:
        dm = [{"demand": m["req"], "response": m["match"], "verdict": _VERDICT[m["status"]]} for m in matrix]
    else:
        dm = [{"demand": d, "response": "", "verdict": "not_applicable"} for d in x["demands"]]
    checks = _checks(an, x, target, lang)
    missing = _missing(x, meta, lang)
    if not ans and not silence and an.get("deadline"):
        d = ap.fmt(an["deadline"])
        missing.append(L(lang, f"ответ органа: срок по ст. 76 АППК РК ещё не истёк (до {d}) — жалоба на бездействие возможна после",
                         f"органның жауабы: ӘРПК 76-бабы бойынша мерзім әлі өтпеген ({d} дейін) — әрекетсіздікке шағым одан кейін"))
    oc = lo.outcome(checks, dm, missing)
    if target == "application" or (not ans and not silence):
        draft = _first_application(x, meta, lang)     # the user is asking to write to the body: always a draft
    elif oc == "violations":
        draft = _TEMPLATE_NOTE.sub("", ap.build_draft(facts, an, _l(lang))["text"]).rstrip()
    else:
        draft = ""                                     # no forced complaint without a violation (render_text explains)
    first = (x["demands"] or ap.split_sentences(ans or app) or [""])[0][:300]
    authority = meta.get("authority") or ""
    subject = (f"{authority}: " if authority else "") + first
    sig = x["signals"]
    category = (L(lang, "Бездействие (нет ответа)", "Әрекетсіздік (жауап жоқ)") if facts.get("no_answer")
                else L(lang, "Отказ / обременяющий ответ", "Бас тарту / ауыртпалық жауап") if sig.get("refusal")
                else L(lang, "Ответ на обращение", "Жолданымға жауап"))
    return {"status": "in_scope", "area": "none", "subject": subject, "demand_matrix": dm, "checks": checks,
            "classification": {"category": category, "branch": L(lang, "Административное право", "Әкімшілік құқық"),
                               "adilet_section": L(lang, "АППК РК № 350-VI: административная процедура; досудебное "
                                                         "обжалование (ст. 91–100)",
                                                   "ҚР ӘРПК № 350-VI: әкімшілік рәсім; сотқа дейінгі шағымдану (91–100-баптар)")},
            "analysis": _analysis(an, x, matrix, lang, oc, checks), "articles": _articles(an, lang) if oc == "violations" else [],
            "draft_document": draft, "outcome": oc, "missing": missing}


# ---------------------------------------------------------------- the gemini.analyze()-compatible entry point
async def _no_step(_step: str, _status: str) -> None:
    pass


def run(application: str, response: str, meta: dict, lang: str = "ru") -> dict:
    """Synchronous core (tests, scripts)."""
    area = scope(application, response)
    model = models()[0]
    if area:
        return {"status": "out_of_scope", "area": area, "model": model, "models": [model], "result": None}
    x = extract(application, response, meta)
    return {"status": "in_scope", "area": None, "model": model, "models": [model], "result": qualify(x, meta, lang)}


async def analyze(application: str, response: str, meta: dict, lang: str = "ru", on_step=_no_step, **_queue_args) -> dict:
    """gemini.analyze() contract; the queue arguments (on_progress, should_stop, max_wait) are accepted and unused:
    there is no key pool to wait for. CPU work runs in a worker thread — the event loop is never blocked."""
    model = models()[0]
    await on_step("extract", "running")
    area = scope(application, response)
    x = None if area else await asyncio.to_thread(extract, application, response, meta)
    await on_step("extract", "done")
    if area:
        return {"status": "out_of_scope", "area": area, "model": model, "models": [model], "result": None}
    await on_step("qualify", "running")
    result = await asyncio.to_thread(qualify, x, meta, lang)
    await on_step("qualify", "done")
    return {"status": "in_scope", "area": None, "model": model, "models": [model], "result": result}
