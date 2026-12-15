"""Khalen AI V3.0: offline knowledge (golden_library.db), dialogue continuity, the living voice, domain balance.
A synthetic golden library is built with build_library's own writers; OFFLINE_KNOWLEDGE=1; any request to Wikipedia /
Wiktionary would be recorded by a MockTransport (there must be none). python test_engine_v3.py"""
import _paths  # noqa: F401,E402
import os  # noqa: E402
import re  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402

TMP = tempfile.mkdtemp()
LIB = os.path.join(TMP, "golden_library.db")
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"), "GEOIP_PATH": "/nonexistent.mmdb",
                   "GEMINI_API_KEY": "", "SEARCH_CACHE_DB": os.path.join(TMP, "sc.db"), "GOLDEN_LIBRARY_DB": LIB,
                   "OFFLINE_KNOWLEDGE": "1"})

import httpx  # noqa: E402

import build_library as bl  # noqa: E402

fails = []


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


def skip(name, why):
    print("SKIP", name, f"({why})")


# ---------------------------------------------------------------- a synthetic golden library
con = bl.create(LIB + ".tmp")
bl.persona(con, "/nonexistent.db")
bl.add_article(con, "ru", "Искусственный интеллект",
               "Искусственный интеллект — это область науки и технологий, которая создаёт системы, способные решать задачи, "
               "требующие человеческого мышления.\n\n== Философия искусственного интеллекта ==\n"
               "Может ли машина мыслить — центральный вопрос философии искусственного интеллекта. Алан Тьюринг в 1950 году "
               "предложил поведенческий тест, потому что прямое определение мышления оказалось слишком расплывчатым. "
               "Однако философ Джон Сёрл возражал против этого подхода: аргумент китайской комнаты показывает, что манипуляция "
               "символами ещё не означает понимания.\n\n== Применение ==\n"
               "Системы искусственного интеллекта применяются в медицине, транспорте и робототехнике. Например, складские "
               "роботы используют компьютерное зрение, чтобы прокладывать маршрут между стеллажами.\n\n== Критика ==\n"
               "Критики указывают на риски: системы могут ошибаться и воспроизводить предвзятость обучающих данных. "
               "Поэтому важна проверяемость решений и ответственность разработчиков.\n\n== Значение ==\n"
               "Вопрос о мышлении машин меняет и взгляд на человека: понимание оказывается не одной способностью, а набором "
               "навыков, которые можно изучать по отдельности. Это позволяет инженерам строить системы для конкретных задач, "
               "не дожидаясь ответа на философский спор.\n\n== Примечания ==\nСсылки.",
               "https://ru.wikipedia.org/wiki/Искусственный_интеллект", ["ИИ", "Машинный интеллект"])
bl.add_article(con, "ru", "Робототехника",
               "Робототехника — прикладная наука, занимающаяся разработкой автоматизированных технических систем. Современные "
               "роботы используют искусственный интеллект для восприятия среды и принятия решений, поэтому развитие "
               "искусственного интеллекта напрямую ускоряет робототехнику.\n\n== Применение ==\n"
               "Роботы применяются на производстве, в медицине и в быту.",
               "https://ru.wikipedia.org/wiki/Робототехника", ["Роботы", "Робот"])
bl.add_article(con, "ru", "Электрический двигатель",
               "Электрический двигатель — электрическая машина, в которой электрическая энергия преобразуется в механическую. "
               "Основу двигателя составляют статор и ротор.\n\n== Принцип действия ==\n"
               "В основу работы двигателя положен закон электромагнитной индукции. Магнитное поле статора взаимодействует с "
               "током в обмотке ротора, и возникает вращающий момент. Ротор вращается, пока к обмоткам подаётся ток.\n\n"
               "== Применение ==\nЭлектродвигатели широко применяются в транспорте, промышленности и бытовой технике. "
               "Например, электромотор вращает барабан стиральной машины.",
               "https://ru.wikipedia.org/wiki/Электрический_двигатель", ["Электромотор", "Электродвигатель"])
bl.add_article(con, "ru", "Справедливость",
               "Справедливость — понятие о должном, соответствующем представлениям о правах и обязанностях человека. "
               "Философы спорят, совпадает ли справедливость с законом. Однако закон может отставать от представлений общества "
               "о справедливости. Поэтому право развивается, когда общество осознаёт новый смысл справедливости.",
               "https://ru.wikipedia.org/wiki/Справедливость", [])
bl.add_word(con, "ru", "презумпция", {"meanings": ["филос. предположение, основанное на вероятности",
                                                  "юр. предположение, которое признаётся истинным, пока не доказано обратное"],
                                     "synonyms": ["допущение"], "antonyms": [], "hypernyms": ["предположение"],
                                     "etymology": "Происходит от лат. praesumptio «предположение, ожидание».",
                                     "phrases": ["презумпция невиновности"]}, "https://ru.wiktionary.org/wiki/презумпция")
bl.add_word(con, "kk", "су", {"meanings": ["Өзен, көл т.б. түзетін түссіз мөлдір сұйық зат"], "synonyms": [], "antonyms": [],
                              "hypernyms": [], "etymology": "", "phrases": []}, "https://kk.wiktionary.org/wiki/су")
bl.finish(con, {"test": 1}, LIB, LIB + ".tmp")
check("build_library writers: encyclopedia / dictionary / persona tables + contentless FTS, zstd bodies",
      os.path.getsize(LIB) > 0)

import pilot_engine as pe  # noqa: E402
from engine import agent, brain, knowledge_sources as ks, memory_graph as mg, synthesizer as sy, web_search as ws  # noqa: E402

NET = []


async def handler(request: httpx.Request):
    NET.append(request.url.host)
    return httpx.Response(404, text="nf")


ws._transport = httpx.MockTransport(handler)
check("OFFLINE_KNOWLEDGE=1: knowledge_sources + web_search are offline, the cascade is RSS only",
      ks.OFFLINE and ws.OFFLINE and ws.ENGINES == ["rss"], (ks.OFFLINE, ws.ENGINES))

# ---------------------------------------------------------------- 1. local knowledge: speed, aliases, dictionary
arts = ks.encyclopedia("Как устроен электромотор?", "ru", 1)
check("encyclopedia: a redirect alias («Электромотор») -> «Электрический двигатель»", arts and arts[0]["title"] == "Электрический двигатель",
      [a["title"] for a in arts])
t0 = time.perf_counter()
for _ in range(50):
    ks.encyclopedia("робототехника искусственный интеллект", "ru", 2)
ms = (time.perf_counter() - t0) * 1000 / 50
check(f"encyclopedia: FTS5 lookup from NVMe ≤ 5 ms ({ms:.2f} ms)", ms <= 5, ms)
d = ks.dictionary("презумпции")
check("dictionary: the lemma of an inflected form («презумпции» -> «презумпция»), zstd json", d and d["word"] == "презумпция"
      and "допущение" in d["synonyms"], d)
check("dictionary (kk): Kazakh word", (ks.dictionary("су", "kz") or {}).get("lang") == "kk")
check("persona_core: the theses are indexed («От угля к электромотору», «активного хищника»)",
      any("электромотор" in p["title"].lower() for p in ks.persona("уголь электромотор", 3, ("persona",)))
      and any("хищник" in p["title"].lower() for p in ks.persona("активный хищник точность", 3, ("persona",))))

# ---------------------------------------------------------------- 2. the living voice: dictionary + encyclopedia
BAD = re.compile(r"как (искусственный интеллект|языковая модель)|ни для кого не секрет|в современном мире|"
                 r"на сегодняшний день|в рамках данн|ничего не найдено", re.I)
st = pe.new_state("ru")
r = agent.step(st, "Что значит слово презумпция?", "ru")
check("dictionary answer as speech: core meaning, shades, neighbours, origin, set phrases — no officialese",
      r["reply"].startswith(sy.MARK["ru"]) and "это прежде всего" in r["reply"] and "Рядом по смыслу" in r["reply"]
      and "praesumptio" in r["reply"] and "презумпция невиновности" in r["reply"] and not BAD.search(r["reply"]), r["reply"][:600])
st = pe.new_state("ru")
r = agent.step(st, "Как устроен электромотор?", "ru")
check("encyclopedia answer: the essence first (stator / rotor / induction), a bridging beat, licensed card, no «Примечания»",
      ("статор" in r["reply"] or "индукци" in r["reply"]) and any(b in r["reply"] for b in sy.BEATS["ru"]["facet"] + sy.BEATS["ru"]["short"])
      and r["cards"] and "CC BY-SA" in r["cards"][0]["ref"] and "Примечания" not in r["reply"] and not BAD.search(r["reply"]),
      r["reply"][:600])
check("chips continue the thought (Socratic), not a static menu", "Почему это так?" in r["options"], r["options"])
check("no request went to Wikipedia / Wiktionary at runtime", not any("wiki" in h for h in NET), NET)

# ---------------------------------------------------------------- 3. a philosophical dialogue of 5 turns on one thread
st = pe.new_state("ru")
chain = ["Может ли машина мыслить?", "Почему?", "А если наоборот?", "А в чём тогда смысл?", "Причём тут роботы?"]
replies, profiles = [], []
for msg in chain:
    r = agent.step(st, msg, "ru")
    replies.append(r["reply"])
    profiles.append(st.get("profile"))
print("   profiles:", profiles)
check("turn 1: a deep question -> dialectic «Суть -> Контраст -> Синтез и вывод» with a Khalen AI thesis",
      "Суть." in replies[0] and "Контраст." in replies[0] and "Синтез и вывод." in replies[0] and re.search(r"Однако|Критик", replies[0])
      and "С позиции Khalen AI:" in replies[0], replies[0][:900])
check("turns 2–5 stay on the thread (follow), never a dictionary / search reset",
      profiles[0] == "think" and profiles[1:] == ["follow"] * 4, profiles)
check("«Почему?» -> a causal sentence from the same article (потому что / поэтому)",
      re.search(r"потому что|поэтому", replies[1]) and "Причина" in replies[1], replies[1][:400])
check("«А если наоборот?» -> where it breaks (contra-marked sentences)", "наоборот" in replies[2] and
      re.search(r"[Оо]днако|[Кк]ритик|риск", replies[2]), replies[2][:400])
check("«А в чём тогда смысл?» -> meaning: consequences + the persona synthesis", "Смысл" in replies[3], replies[3][:500])
check("«Причём тут роботы?» -> the link: a sentence that holds both ideas (robots + AI)",
      "Связь" in replies[4] and "робот" in replies[4].lower() and "интеллект" in replies[4].lower(), replies[4][:500])

def facts(text):
    return [x.strip() for x in re.findall(r"([^.\n]{30,}?\.)\s*\[\d+\]", text)]

all_facts = [f for rep in replies for f in facts(rep)]
check("continuity: no borrowed sentence is repeated across the 5 turns (used keys in the graph)",
      len(all_facts) == len(set(all_facts)), [f for f in all_facts if all_facts.count(f) > 1][:3])
check("no banned robot clichés in any turn", not any(BAD.search(x) for x in replies))
check("graph focus: short strings + keys only, the thread counted", mg.focus(st) and mg.focus(st)["n"] >= 4
      and all(len(k) == 8 for k in mg.focus(st)["u"]), mg.focus(st))
st2 = pe.new_state("ru")
agent.step(st2, "Как устроен электромотор?", "ru")
r = agent.step(st2, "Раскрой контраст", "ru")
check("«Раскрой контраст» on a technical topic: follow-up, not a reset", st2["profile"] == "follow", st2["profile"])

# ---------------------------------------------------------------- 4. subtext: tone sets depth and rhythm
check("tone: tired / skeptic / irony / excited / philosophical", [mg.tone(x) for x in (
    "устал уже, объясни коротко что такое ИИ", "да ладно, неужели машина может думать", "ну да, конечно, роботы нас заменят",
    "вау, это круто!", "в чём смысл жизни")] == ["tired", "skeptic", "irony", "excited", "philosophical"])
st = pe.new_state("ru")
r_tired = agent.step(st, "Устал, объясни коротко, что такое искусственный интеллект", "ru")
st = pe.new_state("ru")
r_full = agent.step(st, "Что такое искусственный интеллект?", "ru")
check("tired -> a shorter answer with a soft opening", "Коротко, без лишнего." in r_tired["reply"]
      and len(r_tired["reply"]) < len(r_full["reply"]), (len(r_tired["reply"]), len(r_full["reply"])))
st = pe.new_state("ru")
r = agent.step(st, "Да ладно, неужели машина может мыслить?", "ru")
check("skeptic -> facts first, then the contrast", "Сомнение — правильный инструмент" in r["reply"] and "Контраст." in r["reply"],
      r["reply"][:300])

# ---------------------------------------------------------------- 5. honest boundary instead of «ничего не найдено»
st = pe.new_state("ru")
r = agent.step(st, "Что такое квазиобъектность гиперборейцев?", "ru")
check("reflection: names the boundary, asks back, marked as reasoning (Art. 21), no invented source cards",
      r["reply"].startswith(sy.MARK_REFLECT["ru"]) and "граница" in r["reply"] and r["reply"].rstrip().endswith("?")
      and not r["cards"], r["reply"][:400])
st = pe.new_state("ru")
agent.step(st, "Может ли машина мыслить?", "ru")
r = agent.step(st, "Причём тут гиперборейцы?", "ru")
check("reflection on the thread: reasoning by analogy from the active node, not a reset",
      "Искусственный интеллект" in r["reply"] and "гиперборейцы" in r["reply"] and "?" in r["reply"], r["reply"][:400])

# ---------------------------------------------------------------- 6. domain balance: law only when it is law, APPK only for state bodies
def prof(t):
    return brain.understand(pe.new_state("ru"), t)["profile"]

check("«Что важнее: закон или справедливость?» -> philosophy (think), not a legal case", prof("Что важнее: закон или справедливость?") == "think")
check("«Работодатель не платит зарплату два месяца» -> the legal contour", prof("Работодатель не платит зарплату два месяца") == "legal")
if pe.db_ready():
    st = pe.new_state("ru")
    r = agent.step(st, "Работодатель не платит зарплату два месяца", "ru")
    check("a labour question -> Labour Code / CoAO norms, no APPK pushed", r["cards"] and all(c.get("code") != "appk" for c in r["cards"])
          and any(c.get("code") in ("tk", "koap") for c in r["cards"]), [c.get("ref") for c in r["cards"]])
    st = pe.new_state("ru")
    r = agent.step(st, "Продавец не вернул деньги за сломанный телефон", "ru")
    check("a consumer dispute -> no APPK", all(c.get("code") != "appk" for c in r["cards"]), [c.get("ref") for c in r["cards"]])
    st = pe.new_state("ru")
    r = agent.step(st, "Акимат не отвечает на моё заявление уже месяц", "ru")
    check("a state body's silence -> APPK RK", any(c.get("code") == "appk" for c in r["cards"]) or "АППК" in r["reply"],
          [c.get("ref") for c in r["cards"]])
else:
    skip("legal norms balance", "codes_rk.db not found")

from engine import appk_local, embedder  # noqa: E402
import legal_output as lo  # noqa: E402
if embedder.available():
    APP = ("В акимат района\n\nЗаявление\n12.11.2026 я подал заявление о выдаче справки об отсутствии задолженности. Прошу:\n"
           "1) выдать справку об отсутствии задолженности;\n2) разъяснить основания начисления пени за 2025 год;\n"
           "3) провести сверку платежей и устранить ошибку в лицевом счёте.")
    FULL = ("Решение по заявлению.\n\nСправка об отсутствии задолженности выдана, прилагается.\n\n"
            "Пеня за 2025 год начислена в связи с просрочкой платежа по сроку 1 октября, расчёт приложен.\n\n"
            "Сверка платежей проведена, ошибка в лицевом счёте устранена.\n\n"
            "Решение может быть обжаловано в вышестоящий орган или в суд в порядке, установленном АППК РК.")
    res = appk_local.run(APP, FULL, {"authority": "Акимат района", "target_type": "complaint", "appeal_date": "2026-11-12",
                                     "response_date": "2026-12-01"}, "ru")["result"]
    txt = lo.render_text(lo.finalize(res, "ru"), "ru", "complaint")
    check("APPK clean answer: «признаков отписки не выявлено», no forced draft", res["outcome"] == "clean"
          and res["draft_document"] == "" and lo.HEADINGS["ru"]["clean"] in txt)
else:
    skip("APPK clean answer", "no model")

check("still no runtime request to Wikipedia / Wiktionary after every turn", not any("wiki" in h for h in NET), NET)
print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all V3 checks passed'}")
raise SystemExit(1 if fails else 0)
