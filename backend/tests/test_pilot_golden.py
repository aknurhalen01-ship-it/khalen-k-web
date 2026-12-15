"""Golden runs of the LLM-free pilot (pilot_engine.py + pilot_appk.py): a regression net for V2.0.

    python test_pilot_golden.py            # compare with tests/golden/pilot_golden.json
    python test_pilot_golden.py --update   # re-record (only after a deliberate change of behaviour)

Two parts:
* pure — no data files needed (runs anywhere): APPK calendar and art. 76 deadline, date extraction, the demand ↔
  answer matrix, answer signals, the violation graph and the draft, the chat's subject / act / fact detectors;
* data — needs /opt/khalen-k/data/codes_rk.db and emotion_lexicon.json (the server): FTS5 / bm25 search, the
  emotional tone, whole dialogues (episode parking, recall, reset, the APPK sub-mode, offers and drafts).
  The data part is keyed by a fingerprint (codes sync time + lexicon SHA-256): after the weekly codes resync it is
  SKIPPED with a notice until it is re-recorded, never silently compared against another corpus.
Time is frozen (time.time, pilot_appk.today). Texts are synthetic: no personal data."""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

FROZEN_TS = 1765800000
time.time = lambda: float(FROZEN_TS)

import pilot_appk as ap  # noqa: E402
import pilot_engine as eng  # noqa: E402

ap.today = lambda: dt.date(2026, 12, 15)
GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden", "pilot_golden.json")

APP_TEXT = ("В акимат района\nот гражданина [ФИО]\n\nЗаявление\n"
            "12.11.2026 я подал заявление о выдаче справки об отсутствии задолженности по земельному участку. "
            "Прошу:\n1) выдать справку об отсутствии задолженности;\n"
            "2) разъяснить основания начисления пени за 2025 год;\n"
            "3) провести сверку платежей и устранить ошибку в лицевом счёте.\n"
            "Также прошу рассмотреть обращение в срок, установленный статьёй 76 АППК РК.")
ANS_FORMAL = ("На ваше обращение сообщаем следующее. Информация о начислениях размещена на портале. "
              "Оснований для выдачи справки не имеется.")
ANS_FULL = ("Решение по заявлению.\n\nСправка об отсутствии задолженности выдана, прилагается.\n\n"
            "Пеня за 2025 год начислена в связи с просрочкой платежа по сроку 1 октября, расчёт приложен.\n\n"
            "Сверка платежей проведена, ошибка в лицевом счёте устранена.\n\n"
            "Решение может быть обжаловано в вышестоящий орган или в суд в порядке, установленном АППК РК.")
DATES = ["Ответ получен 5 декабря 2026 года", "обращение от 12.11.2026, ответ 01.12.26", "вчера отказали",
         "2026 жылғы 3 желтоқсан", "15 қараша 2026 жылы", "сегодня пришёл ответ", "в 2014 году и 31.02.2026"]
CHAT_TEXTS = [
    ("ru", "Врач в поликлинике нагрубил мне и отказал в приёме, есть аудиозапись"),
    ("ru", "Работодатель задерживает зарплату уже 2 месяца, долг 350 000 тенге"),
    ("ru", "Коллекторы названивают ночью и угрожают родственникам"),
    ("ru", "Соседи затопили квартиру 3 декабря, есть фото и акт КСК"),
    ("ru", "Меня уволили по собственному, хотя я не писал заявление"),
    ("ru", "Отказали устно в приёме заявления в акимате"),
    ("ru", "Виновник ДТП скрылся с места, страховая не платит"),
    ("kz", "Дәрігер ауруханада дөрекілік көрсетті, куәгерлер бар"),
    ("kz", "Жалақыны үш ай бойы төлемей жатыр"),
    ("ru", "Статья 131. Оскорбление, то есть унижение чести и достоинства другого лица, выраженное в неприличной "
           "форме, наказывается штрафом в размере до ста месячных расчетных показателей"),
    ("ru", "Как правильно оформить расписку о займе?"),
    ("ru", "Я в полной растерянности и очень боюсь, не знаю что делать!!"),
]
SEARCHES = [
    ("оскорбление в неприличной форме", None, "ru"), ("задержка выплаты заработной платы", ["tk", "koap"], "ru"),
    ("возврат товара ненадлежащего качества", ["gk"], "ru"), ("срок рассмотрения обращения", ["appk"], "ru"),
    ("коллектор звонит ночью", None, "ru"), ("соседи затопили квартиру ущерб", None, "ru"),
    ("алименты на ребёнка", ["kobs"], "ru"), ("жалақыны кешіктіру", None, "kz"), ("қорлау", ["uk"], "kz"),
]
DIALOGS = [
    ("ru", ["Врач в поликлинике нагрубил мне и отказал в приёме", "у меня есть аудиозапись", "что делать дальше?",
            "это другая ситуация: задерживают зарплату уже 2 месяца", "вернёмся к врачу", "OPT:0"]),
    ("ru", ["Продавец отказался вернуть деньги за бракованный телефон", "OPT:0", "OPT:0"]),
    ("ru", ["Акимат отказал в выдаче справки письмом", "OPT:0", APP_TEXT, ANS_FORMAL, "12.11.2026", "05.12.2026",
            "нет", "OPT:0", "OPT:0"]),
    ("kz", ["Дәрігер ауруханада дөрекілік көрсетті", "басқа жағдай", "Жалақыны кешіктіреді", "OPT:0"]),
    ("ru", ["Как правильно оформить расписку о займе?", "OPT:0"]),
    ("ru", ["Я в смятении", "Меня оштрафовали за парковку, протокол составили без меня", "заново", "Мошенники списали деньги с карты"]),
]


def _cards(cards):
    return [{k: c.get(k) for k in ("type", "code", "num", "ref", "title", "quote", "url") if k in c} for c in cards or []]


def _turn(res):
    return {"reply": res["reply"], "options": res["options"], "cards": _cards(res["cards"]), "draft": res["draft"]}


def pure() -> dict:
    out = {}
    out["holidays_2026"] = sorted(d.isoformat() for d in ap.holidays(2026))
    out["art76_deadlines"] = {d: ap.add_workdays(dt.date.fromisoformat(d), ap.TERM_DAYS).isoformat()
                              for d in ("2026-11-12", "2026-12-10", "2026-12-12", "2026-03-06", "2026-12-31")}
    out["workdays_between"] = ap.workdays_between(dt.date(2026, 11, 12), dt.date(2026, 12, 15))
    out["add_months"] = ap.add_months(dt.date(2026, 1, 31), 1).isoformat()
    out["find_dates"] = {s: [d.isoformat() for d in ap.find_dates(s)] for s in DATES}
    out["demands"] = ap.extract_demands(APP_TEXT)
    out["matrix_formal"] = ap.check_demands(APP_TEXT, ANS_FORMAL)
    out["matrix_full"] = ap.check_demands(APP_TEXT, ANS_FULL)
    out["signals_formal"] = ap.answer_signals(ANS_FORMAL)
    out["signals_full"] = ap.answer_signals(ANS_FULL)
    out["search_articles"] = {q: ap.search_articles(q) for q in ("не ответили в срок", "отказ без заслушивания",
                                                                 "информационное письмо вместо решения", "обжалование в суд")}
    for name, ans, extra in (("formal", ANS_FORMAL, {}), ("silence", None, {"no_answer": True}),
                             ("full", ANS_FULL, {"hearing": "yes"})):
        facts = ap._facts()
        facts.update(application=APP_TEXT, answer=ans, date_app="2026-11-12",
                     date_answer=None if ans is None else "2026-12-05", **extra)
        for lang in ("ru", "kz"):
            an = ap.analyze(facts, lang)
            out[f"analyze_{name}_{lang}"] = an
            out[f"draft_{name}_{lang}"] = ap.build_draft(facts, an, lang)
    out["chat_detect"] = [{"text": t, "subject": eng.detect(t), "acts": eng.detect_acts(t), "who": eng.extract_who(t, None),
                           "facts": eng.extract_facts(t, lang), "expand": eng.expand(t)} for lang, t in CHAT_TEXTS]
    out["tokens"] = {t: [eng.tokens(t), ap.tokens(t)] for _, t in CHAT_TEXTS[:4]} | {APP_TEXT: [eng.tokens(APP_TEXT), ap.tokens(APP_TEXT)]}
    return json.loads(json.dumps(out, ensure_ascii=False, default=str))


def fingerprint():
    if not (eng.db_ready() and eng.LEX_MARKS):
        return None
    c = sqlite3.connect(f"file:{eng.CODES_DB}?mode=ro", uri=True)
    try:
        synced = c.execute("SELECT value FROM meta WHERE key = 'synced_at'").fetchone()[0]
    finally:
        c.close()
    lex = next(p for p in eng.LEXICON_PATHS if p and os.path.isfile(p))
    return {"codes_synced_at": synced, "lexicon_sha256": hashlib.sha256(open(lex, "rb").read()).hexdigest()}


def run_dialog(lang, turns):
    st, log = eng.new_state(lang), []
    res = None
    for t in turns:
        if t.startswith("OPT:"):
            opts = (res or {}).get("options") or []
            i = int(t[4:])
            if i >= len(opts):
                log.append({"user": t, "skipped": "no such option"})
                continue
            t = opts[i]
        res = eng.step(st, t, lang)
        eng.trim(st)
        log.append({"user": t, **_turn(res)})
    log.append({"final": {k: st.get(k) for k in ("mode", "stage", "subject", "topic", "action", "who")},
                "episodes": [e.get("label") for e in st.get("episodes", [])]})
    return log


def data() -> dict:
    out = {"search": [{"q": q, "codes": c, "lang": lang,
                       "hits": [{k: h[k] for k in ("uid", "code", "num", "label", "score")} for h in eng.search_units(q, c, lang, k=5)]}
                      for q, c, lang in SEARCHES]}
    out["tone"] = [{"text": t, "tone": list(eng.detect_tone(t)), "scores": eng.tone_scores(t)} for _, t in CHAT_TEXTS]
    out["dialogs"] = [run_dialog(lang, turns) for lang, turns in DIALOGS]
    return json.loads(json.dumps(out, ensure_ascii=False, default=str))


def diff(path, a, b, out, limit=12):
    if len(out) >= limit:
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            diff(f"{path}.{k}", a.get(k, "<missing>"), b.get(k, "<missing>"), out)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            diff(f"{path}[{i}]", x, y, out)
    elif a != b:
        out.append(f"{path}: golden={str(a)[:160]!r} now={str(b)[:160]!r}")


def main():
    fails = []

    def check(name, golden, now):
        d = []
        diff(name, golden, now, d)
        print(("OK  " if not d else "FAIL"), name, "" if not d else "\n    " + "\n    ".join(d))
        if d:
            fails.append(name)

    fp = fingerprint()
    if "--update" in sys.argv:
        g = {"pure": pure()}
        if fp:
            g["data_fingerprint"], g["data"] = fp, data()
        elif os.path.isfile(GOLDEN):
            old = json.load(open(GOLDEN, encoding="utf-8"))
            g["data_fingerprint"], g["data"] = old.get("data_fingerprint"), old.get("data")
        os.makedirs(os.path.dirname(GOLDEN), exist_ok=True)
        with open(GOLDEN, "w", encoding="utf-8") as f:
            json.dump(g, f, ensure_ascii=False, indent=1, sort_keys=True)
        print(f"recorded {GOLDEN} (data part: {'recorded' if fp else 'kept / none — no codes_rk.db + lexicon here'})")
        return 0
    g = json.load(open(GOLDEN, encoding="utf-8"))
    now = pure()
    for k in g["pure"]:
        check(f"pure.{k}", g["pure"][k], now.get(k))
    if not fp:
        print("SKIP data part: no codes_rk.db / emotion_lexicon.json here (runs on the server)")
    elif fp != g.get("data_fingerprint"):
        print(f"SKIP data part: corpus changed {g.get('data_fingerprint')} -> {fp}; re-record with --update after review")
    else:
        dn = data()
        check("data.search", g["data"]["search"], dn["search"])
        check("data.tone", g["data"]["tone"], dn["tone"])
        for i, (gd, nd) in enumerate(zip(g["data"]["dialogs"], dn["dialogs"])):
            check(f"data.dialog[{i}]", gd, nd)
    print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all pilot golden checks passed'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
