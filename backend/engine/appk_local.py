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
Substance over paper (V3.1): a demand counts as answered only if the matched paragraph carries an ACT on the
applicant's facts (engine/substance.py: actions + concrete markers + the «decided» vs «brush-off» centroids);
letterhead, signature and the art. 80 appeal clause give no credit. A well-formatted retelling of norms is a hidden
brush-off («formal»: art. 10, 72, 79). Norms come from codes_rk.db with adilet.zan.kz Text Fragment links
(#anchor:~:text=…), and the analysis carries [label](url) link markers (legal_output protects them).
Without the model files it still works on TF-IDF (pilot_appk.check_demands): model «local-tfidf».
Scope: conservative — only an obvious criminal-procedure matter is «out_of_scope» (area «criminal»)."""
import asyncio
import datetime as dt
import functools
import re
import sqlite3

import legal_output as lo
import pilot_appk as ap
from engine import embedder, substance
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
        return _tfidf_matrix(application, response, paras)
    vecs = embedder.embed(demands + paras)
    sem = vecs[:len(demands)] @ vecs[len(demands):].T
    bm = ap.BM25([lemmas(p) for p in paras])
    out = []
    for i, d in enumerate(demands):
        bms = bm.scores(lemmas(d))
        top = max(bms) or 1.0
        comb = [W_SEM * min(1.0, max(0.0, (float(sem[i][j]) - SEM_LO) / (SEM_HI - SEM_LO)))
                + W_LEX * (b / top) * min(1.0, top / 4) for j, b in enumerate(bms)]
        order = sorted(range(len(paras)), key=lambda k: -comb[k])
        j = order[0]
        s = comb[j]
        status = "ok" if s >= OK_AT else ("partial" if s >= PARTIAL_AT else "ignored")
        why = "weak" if status == "partial" else ""
        if status == "ok":
            status, why, j = _substance(paras, [k for k in order[:3] if comb[k] >= PARTIAL_AT] or [j])
        out.append({"req": d, "status": status, "why": why, "score": round(s, 3), "sem": round(float(sem[i][j]), 3),
                    "match": paras[j][:240] if status != "ignored" else ""})
    return out


def _substance(paras: list[str], idx: list[int]) -> tuple[str, str, int]:
    """Among the paragraphs that speak about the demand: one with an ACT on the facts -> answered; a bare refusal or
    a retelling of norms / «к сведению» / «разъясняем порядок» -> a hidden brush-off (status «partial» = «formal»)."""
    for k in idx:
        if not _is_bare_refusal(paras[k]) and substance.assess(paras[k])["substantive"]:
            return "ok", "", k
    return "partial", ("refusal" if _is_bare_refusal(paras[idx[0]]) else "boilerplate"), idx[0]


def _tfidf_matrix(application: str, response: str, paras: list[str]) -> list[dict]:
    """No model: the TF-IDF matrix of pilot_appk, with the same substance pass (lexical only)."""
    out = []
    for m in ap.check_demands(application, response):
        m = {**m, "why": "weak" if m["status"] == "partial" else ""}
        if m["status"] == "ok":
            k = next((i for i, p in enumerate(paras) if m.get("match") and m["match"][:60] in p), None)
            if k is not None:
                m["status"], m["why"], _ = _substance(paras, [k])
        out.append(m)
    return out


def _is_bare_refusal(para: str) -> bool:
    return bool((ap.RX["refusal"].search(para) or _REFUSAL_EXTRA.search(para)) and not ap.RX["citation"].search(para))


_VERDICT = {"ok": "answered", "partial": "formal", "ignored": "ignored"}
V = ap.V


def _sharpen(an: dict, matrix: list[dict], x: dict, lang: str) -> None:
    """Substance over paper: demands closed by a retelling of norms become a hidden brush-off (art. 10, 72, 79)."""
    found, notes = an["found"], an["notes"]
    formal = [m for m in matrix if m["status"] == "partial"]
    if formal:
        if "partial" in found:
            found.remove("partial")
            notes.pop("partial", None)
        refusal = sum(1 for m in formal if m.get("why") == "refusal")
        found.insert(0, "brushoff")
        notes["brushoff"] = L(
            lang, f"Без решения по существу закрыто требований: {len(formal)} из {len(matrix)}. "
                  + ("Орган пересказал общие нормы, «принял к сведению» или разъяснил порядок, но не совершил действий и не "
                     "дал предметного мотивированного ответа по вашим фактам" if refusal < len(formal) else
                     "Отказ дан без исследования ваших фактов и без правового обоснования")
                  + ". Оформление бланка и разъяснение порядка обжалования этого не меняют: нарушены принципы "
                    "всестороннего, полного и объективного исследования обстоятельств (ст. 10, 72 АППК РК) и требование "
                    "законности и обоснованности акта (ст. 79).",
            f"Мәні бойынша шешілмей жабылған талаптар: {len(matrix)}-тен {len(formal)}. Орган жалпы нормаларды қайталап, "
            "«назарға алып» немесе тәртіпті түсіндіріп, сіздің деректеріңіз бойынша нақты әрекет жасамаған және уәжді жауап "
            "бермеген. Бланктің ресімделуі мен шағымдану тәртібін түсіндіру мұны өзгертпейді: мән-жайларды жан-жақты, толық "
            "және объективті зерттеу қағидаттары (ӘРПК 10, 72-баптар) және актінің заңдылығы мен негізділігі (79-бап) бұзылған.")
    elif not matrix and x["paragraphs"] and substance.boilerplate_only(x["paragraphs"]):
        an["boiler_only"] = True


def _checks(an: dict, x: dict, target: str, lang: str, dm: list | None = None) -> list[dict]:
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
    # «решение по существу» — the only thing that counts; the letterhead and the appeal clause give no credit
    dm = dm or []
    viol = [c for c in ("brushoff", "ignored", "letter", "no_reason") if c in found]
    risk = [c for c in ("partial", "formal", "no_appeal") if c in found]
    answered = [m for m in dm if m.get("verdict") == "answered"]
    if viol:
        res.append(item("act_requisites", "violation", note(*viol, *risk)))
    elif facts.get("no_answer"):
        res.append(item("act_requisites", "not_applicable", L(lang, "Ответа нет — оценивать по существу нечего.",
                                                              "Жауап жоқ — мәні бойынша бағалайтын ештеңе жоқ.")))
    elif an.get("boiler_only"):
        res.append(item("act_requisites", "risk", L(
            lang, "Ответ состоит из пересказа общих норм без единого действия по вашим фактам — признак скрытой отписки "
                  "(ст. 10, 72, 79 АППК РК). Приложите текст обращения, чтобы сверить каждое требование.",
            "Жауап сіздің деректеріңіз бойынша бірде-бір әрекетсіз жалпы нормаларды қайталаудан тұрады — жасырын "
            "формальды жауап белгісі (ӘРПК 10, 72, 79-баптар). Әр талапты салыстыру үшін жолданым мәтінін қосыңыз.")))
    elif risk:
        res.append(item("act_requisites", "risk", note(*risk)))
    elif dm and len(answered) == len(dm):
        res.append(item("act_requisites", "ok", L(
            lang, f"Вопрос решён по существу: по каждому требованию ({len(dm)} из {len(dm)}) в ответе есть конкретное действие, "
                  "решение или предметный мотивированный ответ по фактам (ст. 72, 79 АППК РК).",
            f"Мәселе мәні бойынша шешілген: әр талап бойынша ({len(dm)}-тен {len(dm)}) жауапта нақты әрекет, шешім немесе "
            "деректер бойынша уәжді жауап бар (ӘРПК 72, 79-баптар).")))
    else:
        res.append(item("act_requisites", "insufficient_data", L(
            lang, "Без текста обращения нельзя проверить, решён ли вопрос по существу. Шапка бланка, подпись и разъяснение "
                  "порядка обжалования о законности ответа ничего не говорят.",
            "Жолданым мәтінінсіз мәселенің мәні бойынша шешілгенін тексеру мүмкін емес. Бланк, қолтаңба және шағымдану "
            "тәртібін түсіндіру жауаптың заңдылығы туралы ештеңе айтпайды.")))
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


# ---------------------------------------------------------------- norms: codes_rk.db + adilet.zan.kz Text Fragment links
FULL = {"gk": ("Гражданский кодекс Республики Казахстан", "Қазақстан Республикасының Азаматтық кодексі"),
        "koap": ("Кодекс Республики Казахстан об административных правонарушениях",
                 "Әкімшілік құқық бұзушылық туралы Қазақстан Республикасының кодексі"),
        "tk": ("Трудовой кодекс Республики Казахстан", "Қазақстан Республикасының Еңбек кодексі"),
        "kobs": ("Кодекс Республики Казахстан о браке (супружестве) и семье",
                 "Неке (ерлі-зайыптылық) және отбасы туралы Қазақстан Республикасының кодексі")}
SHORT = {"appk": ("АППК РК", "ҚР ӘРПК"), "gk": ("ГК РК", "ҚР АК"), "koap": ("КоАП РК", "ҚР ӘҚБтК"), "tk": ("ТК РК", "ҚР ЕК"),
         "kobs": ("КоБС РК", "ҚР НОК")}
PROFILE_CODES = ("gk", "koap", "tk", "kobs")     # the criminal code stays out: an APPC dispute is not an accusation
NORM_RANK = 0.70                                 # hybrid rank score: below this a «profile norm» is a guess
_CITED = {"appk": r"АППК|процедурно-процессуальн|ӘРПК", "tk": r"трудов\w*\s+кодекс|\bТК\s+РК|еңбек кодекс",
          "gk": r"гражданск\w*\s+кодекс|\bГК\s+РК|азаматтық кодекс", "koap": r"КоАП|об административных правонарушениях",
          "kobs": r"о браке|КоБС|неке", "law": r"\bзакон\w*\s+(РК|Республики)|\bзаң\w*"}


def _mk(label: str, url: str) -> str:
    """A structured link marker inside the analysis: [label](url) — legal_output keeps it through the Zero-PII pass,
    validates the URL (adilet.zan.kz only) and the client renders it as a link to the highlighted paragraph."""
    return f"[{label}]({url})" if url else label


@functools.lru_cache(maxsize=512)
def unit_link(code: str, num, lang: str, hint: str = "") -> str:
    """The adilet.zan.kz link of the article's sub-point that fits `hint` best, with the Text Fragment highlight
    (#anchor:~:text=…) built by sync_codes; the article URL as a fallback; "" without codes_rk.db."""
    import pilot_engine as pe
    if not pe.db_ready():
        return ""
    con = pe._db()
    try:
        rows = con.execute(
            "SELECT u.url, u.text, a.url FROM units u JOIN articles a ON a.id = u.article_id WHERE a.code = ? AND a.lang = ? "
            "AND a.num = ? AND a.is_repealed = 0 AND u.is_repealed = 0 ORDER BY u.seq LIMIT 40",
            (code, "kaz" if _l(lang) == "kz" else "rus", str(num))).fetchall()
    except sqlite3.Error:
        return ""
    finally:
        con.close()
    if not rows:
        return ""
    want = set(lemmas(hint)) if hint else set()
    best = max(rows, key=lambda r: len(want & set(lemmas((r[1] or "")[:400])))) if want else rows[0]
    return best[0] or best[2] or ""


def _appk_refs(nums, lang: str, hint: str) -> str:
    return " · ".join(_mk(L(lang, f"ст. {n} АППК РК", f"ӘРПК {n}-бап"), unit_link("appk", n, lang, hint)) for n in nums)


def profile_norms(x: dict, lang: str, k: int = 2) -> list[dict]:
    """The norms of the dispute itself (ГК / КоАП / ТК / КоБС) for the applicant's demands: hybrid search over
    codes_rk.db (FTS5 top-60 -> rubert-tiny2 rerank); only confident hits (rank ≥ NORM_RANK + a shared title word)."""
    q = " ".join(x["demands"][:4]) or (x["facts"].get("application") or "")[:700]
    if not q.strip():
        return []
    try:
        from engine import search
        hits = search.search(q, codes=PROFILE_CODES, lang=_l(lang), k=6)
    except Exception:  # noqa: BLE001 — no base / no model: the APPC part of the analysis stands on its own
        return []
    want = set(lemmas(q))
    # calibrated on codes_rk.db: on-topic norms score ≥ 0.70 and share a word with the request in their TITLE;
    # «nearby» norms of another field (a tax-debt request -> «выдача трудовых документов») stay below
    return [h for h in hits if h.get("rank_score", 0) >= NORM_RANK and want & set(lemmas(h["title"]))][:k]


def substitution(answer: str, profile: list[dict], lang: str) -> str:
    """The body leans on other norms than the ones the dispute is about — a sign of a substituted subject."""
    if not answer or not profile or not ap.RX["citation"].search(answer):
        return ""
    cited = {c for c, rx in _CITED.items() if re.search(rx, answer, re.I)}
    codes = list(dict.fromkeys(h["code"] for h in profile))
    if not cited or set(codes) & cited:
        return ""
    names = ", ".join(L(lang, "законы РК", "ҚР заңдары") if c == "law" else L(lang, *SHORT[c]) for c in sorted(cited))
    refs = " · ".join(_mk(L(lang, f"ст. {h['num']} {SHORT[h['code']][0]}", f"{SHORT[h['code']][1]} {h['num']}-бап"),
                          h.get("url") or h.get("article_url") or "") for h in profile)
    return L(lang, f"Возможна подмена норм: орган опирается на {names}, а по сути вашего спора применимы {refs}. Ответ со "
                   "ссылками на непрофильные нормы не разрешает вопрос по существу (ст. 79 АППК РК).",
             f"Нормалар ауыстырылуы мүмкін: орган {names} сүйенеді, ал дауыңыздың мәні бойынша {refs} қолданылады. "
             "Бейінді емес нормаларға сілтейтін жауап мәселені мәні бойынша шешпейді (ӘРПК 79-бап).")


def _articles(an: dict, lang: str, profile=(), oc: str = "violations") -> list[dict]:
    act = L(lang, APPC, APPC_KZ)
    out = []
    if oc == "violations":
        for code in an["found"]:
            title_ru, title_kz, nums, _sev = V[code]
            out.append({"act_name": act, "article": L(lang, "ст. ", "") + ", ".join(str(n) for n in nums) + L(lang, "", "-баптар"),
                        "violation_reason": f"{L(lang, title_ru, title_kz)}. {an['notes'][code]}",
                        "adilet_url": unit_link("appk", nums[0], lang, title_ru), "kind": "procedure"})
    elif oc == "clean":
        out.append({"act_name": act, "article": L(lang, "ст. 72, 79", "72, 79-баптар"), "violation_reason": L(
            lang, "Обстоятельства исследуются всесторонне, акт должен быть законным, обоснованным и разрешать вопросы "
                  "обращения — по этому ответу требование выполнено.",
            "Мән-жайлар жан-жақты зерттеледі, акт заңды, негізделген және жолданым мәселелерін шешетін болуы тиіс — бұл "
            "жауап бойынша талап орындалған."), "adilet_url": unit_link("appk", 79, lang, "законный обоснованный"),
            "kind": "procedure"})
    for h in profile:
        quote = h["text"] if len(h["text"]) <= 260 else h["text"][:250].rsplit(" ", 1)[0] + " …"
        out.append({"act_name": L(lang, *FULL[h["code"]]), "article": L(lang, f"ст. {h['num']}", f"{h['num']}-бап"),
                    "violation_reason": L(lang, "Профильная норма по сути спора", "Даудың мәні бойынша бейінді норма")
                    + f": {h['title']}. «{quote}»", "adilet_url": h.get("url") or h.get("article_url") or "",
                    "kind": "profile"})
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


def _analysis(an: dict, x: dict, matrix: list[dict], lang: str, oc: str = "violations", checks=(), profile=(),
              subst: str = "") -> str:
    """The legal analysis shaped by the real outcome: the violations found / an honest «no brush-off» assessment /
    what is missing and which procedural risks remain."""
    parts = []
    n = {s: sum(1 for m in matrix if m["status"] == s) for s in ("ok", "partial", "ignored")}
    if oc == "clean":
        dl = next((c["finding"] for c in checks if c["check"] == "deadlines"), "")
        parts.append(L(lang, "Вопрос рассмотрен по существу — признаков скрытой отписки не выявлено.",
                       "Мәселе мәні бойынша қаралды — жасырын формальды жауап белгілері анықталмады."))
        if matrix:
            parts.append(L(lang, f"Орган решил по существу все заявленные требования ({n['ok']} из {len(matrix)}): по каждому "
                                 "в ответе есть конкретное действие, решение или предметный мотивированный ответ по фактам.",
                           f"Орган барлық талаптарды мәні бойынша шешті ({len(matrix)} ішінен {n['ok']}): әрқайсысы бойынша "
                           "жауапта нақты әрекет, шешім немесе деректер бойынша уәжді жауап бар."))
        parts.append(L(lang, f"Сроки соблюдены: {dl}" if dl else "Сроки соблюдены (ст. 76 АППК РК).",
                       f"Мерзімдер сақталған: {dl}" if dl else "Мерзімдер сақталған (ӘРПК 76-бап)."))
        parts.append(L(lang, "Оценка опирается на суть, а не на бумагу: шапка бланка, подпись и разъяснение порядка обжалования "
                             "в зачёт не идут — засчитаны только действия и решения по вашим фактам (",
                       "Баға қағазға емес, мәнге сүйенеді: бланк, қолтаңба және шағымдану тәртібін түсіндіру есепке "
                       "алынбайды — тек сіздің деректеріңіз бойынша әрекеттер мен шешімдер ескерілді (")
                     + _appk_refs((72, 79), lang, "всесторонне обоснованный") + ").")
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
            parts.append(f"— {L(lang, V[code][0], V[code][1])}: {an['notes'][code]} "
                         f"→ {_appk_refs(V[code][2], lang, V[code][0])}")
    if matrix and oc != "clean":
        parts.append(L(lang, f"Требования обращения: {len(matrix)}; решено по существу — {n['ok']}, скрытая отписка — "
                             f"{n['partial']}, проигнорировано — {n['ignored']} (смысловое сравнение каждого требования с "
                             "абзацами ответа и проверка, есть ли в нём действие по фактам).",
                       f"Жолданым талаптары: {len(matrix)}; мәні бойынша шешілді — {n['ok']}, жасырын формальды жауап — "
                       f"{n['partial']}, елеусіз қалды — {n['ignored']} (әр талапты жауап абзацтарымен мағыналық салыстыру)."))
    if subst:
        parts.append(subst)
    elif profile and oc != "clean":
        parts.append(L(lang, "Профильные нормы по сути спора: ", "Даудың мәні бойынша бейінді нормалар: ") + " · ".join(
            _mk(L(lang, f"ст. {h['num']} {SHORT[h['code']][0]}", f"{SHORT[h['code']][1]} {h['num']}-бап"),
                h.get("url") or h.get("article_url") or "") for h in profile) + L(
            lang, " — сверьте, ответил ли орган с их учётом.", " — орган оларды ескеріп жауап бергенін тексеріңіз."))
    if oc == "violations":
        for d in an["deadlines"]:
            parts.append(f"{d['label']}" + (f": {d['date']}" if d.get("date") else "") + (f" ({d['note']})" if d.get("note") else ""))
    parts.append(L(lang, "Khalen AI · когнитивный ИИ без выдумок: разбор выполнен локальным движком на сервере (АППК РК и "
                         "кодексы РК из ИПС adilet.zan.kz + смысловая модель rubert-tiny2), без облачных сервисов; каждая норма — "
                         "со ссылкой на подсвеченный абзац на adilet.zan.kz. Это справка, не юридическая консультация.",
                   "Khalen AI · ойдан шығармайтын когнитивті ЖИ: талдауды серверде жергілікті қозғалтқыш жасады (ҚР ӘРПК "
                   "және adilet.zan.kz кодекстері + rubert-tiny2 мағыналық моделі), бұлтты сервистерсіз; әр норма "
                   "adilet.zan.kz белгіленген абзацына сілтемемен. Бұл анықтама, заң кеңесі емес."))
    return "\n".join(parts)


def qualify(x: dict, meta: dict, lang: str) -> dict:
    facts, target = x["facts"], meta.get("target_type") or "complaint"
    app, ans = facts.get("application") or "", facts.get("answer") or ""
    matrix = demand_matrix(app, ans, x["demands"], x["paragraphs"]) if (app and ans) else []
    an = ap.analyze(facts, _l(lang), checks=matrix, signals=x["signals"] if ans else None)
    _sharpen(an, matrix, x, lang)
    silence = "silence" in an["found"]          # no answer and the art. 76 term is over: a complaint on inaction
    if matrix:
        dm = [{"demand": m["req"], "response": m["match"], "verdict": _VERDICT[m["status"]]} for m in matrix]
    else:
        dm = [{"demand": d, "response": "", "verdict": "not_applicable"} for d in x["demands"]]
    checks = _checks(an, x, target, lang, dm)
    missing = _missing(x, meta, lang)
    if not ans and not silence and an.get("deadline"):
        d = ap.fmt(an["deadline"])
        missing.append(L(lang, f"ответ органа: срок по ст. 76 АППК РК ещё не истёк (до {d}) — жалоба на бездействие возможна после",
                         f"органның жауабы: ӘРПК 76-бабы бойынша мерзім әлі өтпеген ({d} дейін) — әрекетсіздікке шағым одан кейін"))
    oc = lo.outcome(checks, dm, missing)
    profile = profile_norms(x, lang) if app else []
    subst = substitution(ans, profile, lang)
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
            "analysis": _analysis(an, x, matrix, lang, oc, checks, profile, subst), "articles": _articles(an, lang, profile, oc),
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
