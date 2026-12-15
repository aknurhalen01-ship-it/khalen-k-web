"""Khalen AI V2.0 local engine (backend/engine/): WordPiece, lemmas, rubert-tiny2 INT8 embeddings, Single-Flight,
hybrid search, the local APPC analyzer and the AI_ENGINE=local switch of /api/lawyer/analyze(-stream).
Real ASGI app, throw-away DB: python test_engine_local.py

The model-dependent checks need the model files (backend/models/rubert-tiny2-int8 or
/opt/khalen-k/data/models/rubert-tiny2-int8) and onnxruntime + numpy + pymorphy3; without them they are SKIPPED.
The search check needs codes_rk.db (the server). All texts are synthetic."""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio  # noqa: E402
import contextlib  # noqa: E402
import datetime as dt  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"),
                   "GEOIP_PATH": "/nonexistent.mmdb", "GEMINI_API_KEY": "", "AI_ENGINE": "local"})

import legal_output as lo  # noqa: E402
import pilot_appk as ap  # noqa: E402
import pilot_engine as pe  # noqa: E402
from engine import appk_local, embedder, search, text  # noqa: E402
from engine.wordpiece import WordPiece  # noqa: E402
from pii import scrub_pii  # noqa: E402

ap.today = lambda: dt.date(2026, 12, 15)
fails = []


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


def skip(name, why):
    print("SKIP", name, f"({why})")


try:
    import pymorphy3  # noqa: F401
    HAVE_MORPH = True
except ImportError:
    HAVE_MORPH = False
HAVE_MODEL = embedder.available()

# ---------------------------------------------------------------- 1. WordPiece (pinned ids: verified against the official tokenizer)
mdir = embedder.model_dir()
if mdir:
    wp = WordPiece(os.path.join(mdir, "vocab.txt"))
    check("wordpiece: «привет мир»", wp.encode("привет мир") == [2, 32840, 9311, 3], wp.encode("привет мир"))
    check("wordpiece: punctuation, digits, abbreviations",
          wp.encode("Прошу рассмотреть обращение по ст. 76 АППК РК.") == [2, 49346, 36448, 33168, 705, 3865, 18, 2077, 68745, 33552, 33838, 18, 3])
    check("wordpiece: Kazakh", wp.encode("Жолданымды қарауды сұраймын")
          == [2, 286, 4375, 38158, 656, 1758, 362, 4222, 25942, 329, 29551, 13496, 17107, 3])
    check("wordpiece: [MASK] stays one token; a word over 100 chars -> [UNK]",
          wp.encode("[MASK] x") == [2, 4, 91, 3] and wp.encode("a" * 120) == [2, 1, 3])
    check("wordpiece: truncated to 256 ids with [SEP] last", len(wp.encode("слово " * 500)) == 256 and wp.encode("слово " * 500)[-1] == 3)
else:
    skip("wordpiece", "no model files")

# ---------------------------------------------------------------- 2. the text pipeline
check("text: the legacy stemmer is shared — chat / APPK / FTS index use one implementation",
      pe.stem is text.stem and ap.stem is text.stem and pe.stem_string("Нарушение сроков") == text.stem_string("Нарушение сроков"))
check("text: kz_stem strips plural + possessive + case («жұмыстарымыздан» -> «жұмыс»)", text.kz_stem("жұмыстарымыздан") == "жұмыс",
      text.kz_stem("жұмыстарымыздан"))
if HAVE_MORPH:
    lm = text.lemmas("Обращения граждан рассмотрены, ответы направлены заявителям")
    check("text: pymorphy3 lemmas (RU)", {"обращение", "гражданин", "рассмотреть", "ответ", "направить", "заявитель"} <= set(lm), lm)
else:
    skip("text: pymorphy3 lemmas", "pymorphy3 not installed")
check("text: scrub is the server's shredder", text.scrub is scrub_pii)

# ---------------------------------------------------------------- 3. embeddings
if HAVE_MODEL:
    import numpy as np
    e = embedder.get()
    v = embedder.embed(["Прошу выдать справку", "Справка выдана заявителю", "Погода сегодня солнечная"])
    check("embedder: shape [n, 312], L2-normalised", v.shape == (3, 312) and np.allclose(np.linalg.norm(v, axis=1), 1, atol=1e-5))
    check("embedder: a demand is closer to its answer than to an unrelated sentence", v[0] @ v[1] > v[0] @ v[2] + 0.05,
          (float(v[0] @ v[1]), float(v[0] @ v[2])))
    e._cache.clear()
    alone = embedder.embed(["Сверка платежей проведена"])[0]
    e._cache.clear()
    together = embedder.embed(["Очень длинный текст " * 20, "Сверка платежей проведена"])[1]
    check("embedder: a vector depends on its text only, not on the other texts of the call (dynamic INT8)",
          np.array_equal(alone, together), float(np.abs(alone - together).max()))
    embedder.embed(["Прошу выдать справку"])
    calls = []
    orig = e._infer
    e._infer = lambda texts: calls.append(list(texts)) or orig(texts)
    embedder.embed(["Прошу выдать справку"])
    check("embedder: LRU cache — a repeated text is not computed again", calls == [], calls)

    async def flight():
        calls.clear()
        t = "Single-Flight: один и тот же запрос"
        a, b, c = await asyncio.gather(embedder.aembed(t), embedder.aembed(t), embedder.aembed(t))
        return a, b, c

    a, b, c = asyncio.run(flight())
    check("embedder: Single-Flight — 3 concurrent aembed() of one text -> 1 inference", len(calls) == 1 and np.allclose(a, c), calls)
    e._infer = orig
else:
    skip("embedder", "no model / onnxruntime")

# ---------------------------------------------------------------- 4. hybrid search (FTS5 top-60 -> rerank)
if HAVE_MODEL and HAVE_MORPH and pe.db_ready():
    t0 = time.perf_counter()
    hits = search.search("работодатель не платит зарплату два месяца", None, "ru", k=5)
    ms = (time.perf_counter() - t0) * 1000
    check("search: re-ranked hits carry sem + rank_score, sorted", hits and all("rank_score" in h for h in hits)
          and [h["rank_score"] for h in hits] == sorted((h["rank_score"] for h in hits), reverse=True), hits[:2])
    check("search: wage delay -> the Labour Code / CoAO in the top 3", any(h["code"] in ("tk", "koap") for h in hits[:3]),
          [(h["code"], h["num"]) for h in hits])
    print(f"     search latency (cold cache, 60 candidates): {ms:.0f} ms")
else:
    skip("search", "needs the model, pymorphy3 and codes_rk.db")

# ---------------------------------------------------------------- 5. the local APPC analyzer
APP = ("В акимат района\n\nЗаявление\n12.11.2026 я подал заявление о выдаче справки об отсутствии задолженности "
       "по земельному участку. Прошу:\n1) выдать справку об отсутствии задолженности;\n"
       "2) разъяснить основания начисления пени за 2025 год;\n3) провести сверку платежей и устранить ошибку в лицевом счёте.")
FORMAL = ("На ваше обращение сообщаем следующее. Информация о начислениях размещена на портале. "
          "Оснований для выдачи справки не имеется.")
FULL = ("Решение по заявлению.\n\nСправка об отсутствии задолженности выдана, прилагается.\n\n"
        "Пеня за 2025 год начислена в связи с просрочкой платежа по сроку 1 октября, расчёт приложен.\n\n"
        "Сверка платежей проведена, ошибка в лицевом счёте устранена.\n\n"
        "Решение может быть обжаловано в вышестоящий орган или в суд в порядке, установленном АППК РК.")
META = {"authority": "Акимат района", "target_type": "complaint", "appeal_date": "2026-11-12", "response_date": "2026-12-01"}


def finalized(res, lang="ru", target="complaint"):
    ai = lo.finalize(res["result"], lang, lambda s: scrub_pii(s)[0])
    return ai, lo.render_text(ai, lang, target)


out = io.StringIO()
with contextlib.redirect_stdout(out):
    r_formal = appk_local.run(APP, FORMAL, {**META, "response_date": "2026-12-10"}, "ru")
    r_full = appk_local.run(APP, FULL, META, "ru")
    r_silence = appk_local.run(APP, "", {**META, "response_date": "", "appeal_date": "2026-11-01"}, "ru")
    r_first = appk_local.run("Во дворе дома не работает освещение уже месяц. Прошу восстановить освещение во дворе.", "",
                             {"target_type": "application", "authority": "Акимат города"}, "ru")
    r_smas = appk_local.run(APP, FORMAL, {**META, "target_type": "smas"}, "ru")
    r_kz = appk_local.run(APP, FORMAL, META, "kk")
    r_crim = appk_local.run("Следователь отказал в возбуждении уголовного дела по моему заявлению о краже, ЕРДР не зарегистрирован.",
                            "Сообщаем, что оснований для досудебного расследования не имеется.", META, "ru")
check("Zero-Log: the engine prints nothing (no text, no score)", out.getvalue() == "", out.getvalue()[:200])

res = r_formal["result"]
check("contract: gemini.analyze() shape {status, area, model, models, result}",
      set(r_formal) == {"status", "area", "model", "models", "result"} and r_formal["status"] == "in_scope")
check("contract: the result has exactly the Gemini schema fields",
      set(res) == {"status", "area", "subject", "demand_matrix", "checks", "classification", "analysis", "articles", "draft_document",
                  "outcome", "missing"})
check("contract: 7 checks in the canonical order with valid statuses",
      [c["check"] for c in res["checks"]] == list(lo.CHECKS) and all(c["status"] in lo.CHECK_STATUSES for c in res["checks"]))
check("contract: gemini._valid_result() would accept it", __import__("gemini")._valid_result(res))
m_formal = [d["verdict"] for d in res["demand_matrix"]]
m_full = [d["verdict"] for d in r_full["result"]["demand_matrix"]]
print("     matrix formal:", m_formal, "| full:", m_full, "| model:", r_formal["model"])
check("matrix: 3 demands found", len(m_formal) == 3 and len(m_full) == 3)
check("matrix: the brush-off answers no demand on the merits", "answered" not in m_formal, m_formal)
check("matrix: the full answer answers ≥ 2 of 3 demands on the merits", m_full.count("answered") >= 2, m_full)
st = {c["check"]: c["status"] for c in res["checks"]}
check("brush-off letter answered 10.12 (term ended 03.12): act_requisites = violation, hearing = risk, deadlines = violation",
      st["act_requisites"] == "violation" and st["hearing"] in ("risk", "violation") and st["deadlines"] == "violation", st)
st_full = {c["check"]: c["status"] for c in r_full["result"]["checks"]}
check("full answer: deadlines ok (answer 01.12 within 15 working days of 12.11), no act violation",
      st_full["deadlines"] == "ok" and st_full["act_requisites"] in ("ok", "risk"), st_full)
st_sil = {c["check"]: c["status"] for c in r_silence["result"]["checks"]}
check("silence: no answer after the art. 76 term -> deadlines = violation, a complaint on inaction",
      st_sil["deadlines"] == "violation" and "ЖАЛОБА" in r_silence["result"]["draft_document"], st_sil)
check("first application (target «application»): an application draft citing art. 73 / 76 / 78–80",
      "ОБРАЩЕНИЕ" in r_first["result"]["draft_document"] and "ст. 76" in r_first["result"]["draft_document"])
check("SMAS: administrative claim draft + pre-trial check raised",
      "АДМИНИСТРАТИВНЫЙ ИСК" in r_smas["result"]["draft_document"]
      and {c["check"]: c["status"] for c in r_smas["result"]["checks"]}["pretrial"] == "risk")
check("Kazakh («kk») -> the Kazakh templates", "ШАҒЫМ" in r_kz["result"]["draft_document"])
check("scope: an obvious criminal-procedure matter -> out_of_scope «criminal», no result",
      r_crim["status"] == "out_of_scope" and r_crim["area"] == "criminal" and r_crim["result"] is None)

ai, txt = finalized(r_formal)
check("legal_output: the draft opens with the Art. 21 (230-VIII) service line", ai["draft_document"].startswith(lo.SERVICE_LINE["ru"]))
check("legal_output: the exported text opens with AI_NOTICE (230-VIII)", txt.startswith(lo.AI_NOTICE["ru"]) and "230-VIII" in txt.splitlines()[0])
check("legal_output: every APPC article links to the adilet.zan.kz APPC page (an exact article / highlight kept)",
      ai["articles"] and all(a["adilet_url"].startswith(lo.ADILET_RU) for a in ai["articles"] if a["kind"] == "procedure")
      and all(a["adilet_url"].startswith("https://adilet.zan.kz/") for a in ai["articles"]), [a["adilet_url"] for a in ai["articles"]])
check("legal_output: the old «шаблоны без ИИ» note is gone (it IS AI output now), empty Дата/Подпись removed",
      "без ИИ" not in ai["draft_document"] and "Подпись: ____" not in ai["draft_document"])
ai_kz, txt_kz = finalized(r_kz, "kk")
check("legal_output (kk): Kazakh AI notice", txt_kz.startswith(lo.AI_NOTICE["kk"]))
pii_app = APP + "\nЗаявитель: Иванов Иван Иванович, ИИН 900101300123, тел. +7 701 123 45 67, ivanov@mail.kz"
ai_p, txt_p = finalized(appk_local.run(pii_app, FORMAL, META, "ru"))
check("Zero-PII: IIN / phone / e-mail never reach the output (finalize re-scrubs)",
      not any(x in txt_p for x in ("900101300123", "701 123 45 67", "ivanov@mail.kz")))


async def steps():
    seen = []

    async def on_step(s, status):
        seen.append(f"{s}:{status}")
    r = await appk_local.analyze(APP, FORMAL, META, "ru", on_step=on_step, on_progress=None, should_stop=None, max_wait=None)
    return seen, r


seen, r = asyncio.run(steps())
check("async analyze(): real steps extract running/done -> qualify running/done", seen ==
      ["extract:running", "extract:done", "qualify:running", "qualify:done"], seen)

# ---------------------------------------------------------------- 6. AI_ENGINE=local through the real endpoints
import app  # noqa: E402

app._init_db()
# ---------------------------------------------------------------- 5a. Әділет links: an exact paragraph, nothing else
HL = "https://adilet.zan.kz/rus/docs/K2000000350#z72:~:text=%D0%B2%D1%81%D0%B5%D1%81%D1%82%D0%BE%D1%80%D0%BE%D0%BD%D0%BD%D0%B5"
check("adilet_url: an APPC article anchor + Text Fragment highlight is kept",
      lo.adilet_url(HL, "АППК РК", "ru") == HL and lo.adilet_url("https://adilet.zan.kz/rus/docs/K1500000414#z123", "ТК РК", "ru")
      == "https://adilet.zan.kz/rus/docs/K1500000414#z123")
check("adilet_url: an unsafe fragment / another host never passes",
      lo.adilet_url("https://adilet.zan.kz/rus/docs/K2000000350#javascript:alert(1)", "АППК РК", "ru") == lo.ADILET_RU
      and lo.adilet_url("https://evil.example/rus/docs/K1500000414#z1", "ТК РК", "ru").startswith("https://adilet.zan.kz/rus/search/"))
fin = lo.finalize({"analysis": f"Нарушены [ст. 72 АППК РК]({HL}) и [ст. 1](https://evil.example/x). ИИН 900101300123.",
                   "articles": [{"act_name": "Трудовой кодекс Республики Казахстан", "article": "ст. 152",
                                 "violation_reason": "Профильная норма", "adilet_url": "https://adilet.zan.kz/rus/docs/K1500000414#z152",
                                 "kind": "profile"}]}, "ru", lambda s: scrub_pii(s)[0])
check("finalize: [label](url) markers survive the Zero-PII pass, URLs validated (foreign -> Әділет search), PII scrubbed",
      f"[ст. 72 АППК РК]({HL})" in fin["analysis"] and "evil.example" not in fin["analysis"]
      and "900101300123" not in fin["analysis"] and fin["articles"][0]["kind"] == "profile"
      and fin["articles"][0]["adilet_url"].endswith("#z152"), fin["analysis"])
check("render_text: markers become plain words", "Нарушены ст. 72 АППК РК и ст. 1." in lo.render_text(fin, "ru", "complaint"))

# ---------------------------------------------------------------- 5b. the structure follows the real outcome (V2.1)
CH = lambda *st: [{"check": c, "status": s} for c, s in zip(("competence", "deadlines", "hearing", "act_requisites"), st)]  # noqa: E731
check("outcome(): a violated check or a formal / ignored demand -> violations",
      lo.outcome(CH("ok", "violation"), []) == "violations" and lo.outcome(CH("ok", "ok"), [{"verdict": "formal"}]) == "violations"
      and lo.outcome(CH("ok", "ok"), [{"verdict": "ignored"}]) == "violations")
check("outcome(): no violation but a key check without data / missing facts -> insufficient; competence alone does not count",
      lo.outcome(CH("ok", "insufficient_data"), []) == "insufficient" and lo.outcome(CH("ok", "ok"), [], ["дата"]) == "insufficient"
      and lo.outcome(CH("insufficient_data", "ok", "not_applicable", "ok"), [{"verdict": "answered"}]) == "clean")
if HAVE_MODEL:
    clean = r_full["result"]
    ai_c, txt_c = finalized(r_full)
    check("clean lawful answer: outcome «clean», every demand answered on the merits, art. 76 term kept",
          clean["outcome"] == "clean" and all(m["verdict"] == "answered" for m in clean["demand_matrix"])
          and next(c for c in clean["checks"] if c["check"] == "deadlines")["status"] == "ok",
          (clean["outcome"], [m["verdict"] for m in clean["demand_matrix"]]))
    check("clean: no forced complaint — draft_document is empty (not a lone service line), no «violated» norms",
          clean["draft_document"] == "" and ai_c["draft_document"] == "" and lo.HEADINGS["ru"]["articles"] not in txt_c
          and all(a["kind"] in ("procedure", "profile") for a in ai_c["articles"]), repr(ai_c["draft_document"][:80]))
    check("clean: the analysis says so honestly (merits, terms, form; a complaint would likely be refused)",
          "признаков скрытой отписки не выявлено" in clean["analysis"] and "ст. 76" in clean["analysis"]
          and "приведёт к отказу" in clean["analysis"], clean["analysis"][:300])
    check("clean: render_text — «ПРАВОВАЯ ОЦЕНКА: ПРИЗНАКОВ ОТПИСКИ НЕ ВЫЯВЛЕНО» + recommendation, no «нарушения», no draft heading",
          lo.HEADINGS["ru"]["clean"] in txt_c and lo.HEADINGS["ru"]["advice"] in txt_c
          and lo.HEADINGS["ru"]["violations"] not in txt_c and lo.HEADINGS["ru"]["complaint"] not in txt_c
          and lo.HEADINGS["ru"]["articles"] not in txt_c and txt_c.startswith(lo.AI_NOTICE["ru"]), txt_c[-700:])
    ai_v, txt_v = finalized(r_formal)
    check("violations: full combat analysis — «СУТЬ ВЫЯВЛЕННЫХ НАРУШЕНИЙ», APPK norms with Әділет links, the draft complaint",
          r_formal["result"]["outcome"] == "violations" and lo.HEADINGS["ru"]["violations"] in txt_v
          and lo.HEADINGS["ru"]["complaint"] in txt_v and ai_v["articles"] and "adilet.zan.kz" in txt_v
          and ai_v["draft_document"].startswith(lo.SERVICE_LINE["ru"]))
    r_nd = appk_local.run(APP.replace("12.11.2026 ", ""), FULL, {"authority": "Акимат района", "target_type": "complaint"}, "ru")
    ai_n, txt_n = finalized(r_nd)
    check("insufficient: no dates -> «НЕДОСТАТОЧНО ДАННЫХ / ПРОЦЕССУАЛЬНЫЕ РИСКИ», the missing facts listed, no draft",
          r_nd["result"]["outcome"] == "insufficient" and lo.HEADINGS["ru"]["insufficient"] in txt_n
          and lo.HEADINGS["ru"]["need"] in txt_n and any("дата подачи" in m for m in ai_n["missing"])
          and any("дата ответа" in m for m in ai_n["missing"]) and ai_n["draft_document"] == ""
          and lo.HEADINGS["ru"]["violations"] not in txt_n, (r_nd["result"]["outcome"], ai_n["missing"]))
    r_na = appk_local.run("", FULL, META, "ru")      # the original application was not attached
    check("insufficient: no original application -> «insufficient», asks for its text, no draft",
          r_na["result"]["outcome"] == "insufficient" and any("первичного обращения" in m for m in r_na["result"]["missing"])
          and r_na["result"]["draft_document"] == "", (r_na["result"]["outcome"], r_na["result"]["missing"]))
    r_soon = appk_local.run(APP, "", {**META, "response_date": "", "appeal_date": dt.date.today().isoformat()}, "ru")
    check("silence before the art. 76 term ends: no complaint on inaction yet — «insufficient», the term is named",
          r_soon["result"]["outcome"] == "insufficient" and any("ещё не истёк" in m for m in r_soon["result"]["missing"]),
          (r_soon["result"]["outcome"], r_soon["result"]["missing"]))
    # V3.1: substance over paper — a perfectly formatted brush-off (letterhead, outgoing number, signature, the art. 91
    # appeal clause, quotes of the law) that decides nothing is a hidden brush-off, not a lawful answer
    POLISHED = ("АКИМАТ РАЙОНА\nОтдел земельных отношений\nИсх. № 3Т-1452 от 01.12.2026\n\n"
                "На Ваше обращение от 12.11.2026, зарегистрированное в установленном порядке, сообщаем следующее.\n\n"
                "В соответствии со статьёй 76 Административного процедурно-процессуального кодекса Республики Казахстан "
                "обращения рассматриваются в срок пятнадцать рабочих дней. Согласно Налоговому кодексу Республики Казахстан "
                "справка об отсутствии задолженности выдаётся в порядке, установленном законодательством.\n\n"
                "Разъясняем, что начисление пени производится в соответствии с законодательством Республики Казахстан за "
                "каждый день просрочки исполнения обязательства.\n\n"
                "Вопрос сверки платежей регулируется нормами действующего законодательства. Рекомендуем обратиться в "
                "уполномоченный орган в установленном законодательством порядке. Ваше обращение принято к сведению.\n\n"
                "В соответствии со статьёй 91 АППК РК в случае несогласия с ответом Вы вправе обжаловать его в вышестоящий "
                "орган или в суд.\n\nЗаместитель акима района")
    r_pol = appk_local.run(APP, POLISHED, META, "ru")
    pol = r_pol["result"]
    v_pol = [m["verdict"] for m in pol["demand_matrix"]]
    st_pol = {c["check"]: c["status"] for c in pol["checks"]}
    ai_pol, txt_pol = finalized(r_pol)
    check("perfectly formatted brush-off: no demand counts as decided — each is a hidden brush-off («formal») or ignored",
          len(v_pol) == 3 and "answered" not in v_pol and v_pol.count("formal") >= 2, v_pol)
    check("perfectly formatted brush-off: letterhead + appeal clause give no credit — act_requisites = violation "
          "(art. 10, 72, 79), the term itself kept", st_pol["act_requisites"] == "violation" and st_pol["deadlines"] == "ok"
          and "ст. 10, 72" in next(c["finding"] for c in pol["checks"] if c["check"] == "act_requisites"), st_pol)
    check("perfectly formatted brush-off: outcome «violations», «Скрытая отписка» in the analysis and a complaint draft "
          "that names it with art. 10, 72, 79", pol["outcome"] == "violations" and "Скрытая отписка" in pol["analysis"]
          and "ЖАЛОБА" in ai_pol["draft_document"] and "Скрытая отписка" in ai_pol["draft_document"]
          and "ст. 10, 72, 79 АППК РК" in ai_pol["draft_document"], (pol["outcome"], pol["analysis"][:300]))
    check("perfectly formatted brush-off: render_text names the verdicts «скрытая отписка»",
          lo.VERDICT_LABELS["ru"]["formal"] in txt_pol and lo.HEADINGS["ru"]["violations"] in txt_pol)
    if pe.db_ready():
        links = lo.LINK_RX.findall(ai_pol["analysis"])
        check("norms: the analysis carries [label](url) markers to the highlighted paragraph in Әділет (codes_rk.db)",
              links and all(u.startswith("https://adilet.zan.kz/") for _, u in links)
              and any(":~:text=" in u for _, u in links), links[:3])
        check("norms: render_text keeps the words of a marker, never the raw [..](..) syntax",
              "](https://" not in txt_pol.split(lo.HEADINGS["ru"]["violations"])[1].split(lo.HEADINGS["ru"]["articles"])[0])
    else:
        skip("norms: Әділет markers from codes_rk.db", "no codes_rk.db")
    ai_kz, txt_kz2 = finalized(appk_local.run(APP, FULL, META, "kk"), "kk")
    check("clean (kk): the Kazakh heading", lo.HEADINGS["kk"]["clean"] in txt_kz2 and ai_kz["draft_document"] == "")
else:
    skip("APPK outcome structure on real texts", "no model (the matrix falls back to TF-IDF)")

check("app: AI_ENGINE=local selects engine/appk_local.py", app.analyzer() is appk_local)
with app.db() as c:
    app.create_account(c, "engine_u", app.bcrypt.hashpw(b"Str0ng-pass", app.bcrypt.gensalt(4)).decode())
    uid = c.execute("SELECT id FROM users WHERE username_lc = 'engine_u'").fetchone()["id"]
    c.execute("UPDATE users SET consent_version = ?, consent_given_at = '2026-12-15T00:00:00', contact_verified = 1, "
              "verified_channel = 'email', verified_hash = 'h-engine' WHERE id = ?", (app.CONSENT_VERSION, uid))
tok = app._issue_token(app.Response(), uid)


async def _call(path, body):
    raw = json.dumps(body).encode()
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "client": ("127.0.0.1", 1),
             "server": ("test", 80), "headers": [(b"host", b"test"), (b"content-type", b"application/json"),
                                                 (b"cookie", f"khalen_token={tok}".encode())]}
    out = {"body": b""}
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            await asyncio.sleep(3600)
        sent = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")
    await app.app(scope, receive, send)
    return out["status"], out["body"]


s, raw = asyncio.run(_call("/api/lawyer/analyze", {"application": APP, "response": FORMAL, "authority": "Акимат района",
                                                    "appeal_date": "2026-11-12", "response_date": "2026-12-10"}))
d = json.loads(raw)
check("POST /api/lawyer/analyze (local): 200, in_scope, archived, charged 1",
      s == 200 and d["status"] == "in_scope" and d["doc_id"] and d["daily_requests_used"] == 1 and d["model"] == appk_local.models()[0],
      (s, str(d)[:300]))
check("…output opens with AI_NOTICE, the draft with the service line",
      d["output"].startswith(lo.AI_NOTICE["ru"]) and d["ai"]["draft_document"].startswith(lo.SERVICE_LINE["ru"]))
s, raw = asyncio.run(_call("/api/lawyer/analyze-stream", {"application": APP, "response": FULL, "authority": "Акимат района",
                                                           "appeal_date": "2026-11-12", "response_date": "2026-12-01"}))
events = [(blk.split("\n")[0][7:], blk) for blk in raw.decode().split("\n\n") if blk.startswith("event: ")]
names = [n for n, _ in events]
steps_seen = [json.loads(b.split("data: ", 1)[1]) for n, b in events if n == "step"]
check("POST /api/lawyer/analyze-stream (local): step events in the real order, then one result",
      s == 200 and [f"{x['step']}:{x['status']}" for x in steps_seen] == ["sanitize:done", "extract:running", "extract:done",
                                                                       "qualify:running", "qualify:done", "verify:running", "verify:done"]
      and names.count("result") == 1 and "queued" not in names, names)
res_ev = json.loads([b for n, b in events if n == "result"][0].split("data: ", 1)[1])
check("…the stream result is the same contract (ai.checks × 7, output marked)",
      len(res_ev["ai"]["checks"]) == 7 and res_ev["output"].startswith(lo.AI_NOTICE["ru"]))
print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all local engine checks passed'}")
raise SystemExit(1 if fails else 0)
