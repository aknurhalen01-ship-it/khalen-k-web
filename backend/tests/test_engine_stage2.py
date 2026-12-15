"""Khalen AI V2.0 stage 2: web cascade, synthesizer / Референт-соавтор, memory graph + Multi-Agent Split, intent router.
No real network: every HTTP request goes to an httpx.MockTransport with synthetic pages. Throw-away DBs.
python test_engine_stage2.py

Model-dependent parts (semantic routing, cosine dedup) degrade to the lexical fallbacks without the model; the norm
checks need codes_rk.db (the server) and are SKIPPED without it. All texts are synthetic."""
import _paths  # noqa: F401,E402
import asyncio  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from urllib.parse import parse_qs, urlsplit  # noqa: E402

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"),
                   "GEOIP_PATH": "/nonexistent.mmdb", "GEMINI_API_KEY": "", "SEARCH_CACHE_DB": os.path.join(TMP, "sc.db"),
                   "WEB_ENGINES": "ddg,startpage,google", "OFFLINE_KNOWLEDGE": "0"})   # the online cascade is tested here

import httpx  # noqa: E402

import pilot_engine as pe  # noqa: E402
from engine import agent, memory_graph as mg, synthesizer as sy, web_search as ws  # noqa: E402

fails = []


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


def skip(name, why):
    print("SKIP", name, f"({why})")


# ---------------------------------------------------------------- synthetic web
def ddg_page(items, ad=True):
    out = ['<html><body><div id="links">']
    if ad:
        out.append('<div class="result result--ad"><a class="result__a" href="https://ads.example.net/x">Купи сейчас</a>'
                   '<a class="result__snippet">Реклама</a></div>')
    for url, title, snip in items:
        u = "//duckduckgo.com/l/?uddg=" + httpx.URL(url).__str__().replace(":", "%3A").replace("/", "%2F") + "&rut=1"
        out.append(f'<div class="result results_links web-result"><h2 class="result__title"><a class="result__a" href="{u}">'
                   f'{title}</a></h2><a class="result__snippet" href="{u}">{snip}</a></div>')
    return "".join(out) + "</div></body></html>"


def sp_page(items):
    return "<html><body>" + "".join(
        f'<div class="result"><a class="result-title result-link" href="{u}"><h2>{t}</h2></a><p class="description">{s}</p></div>'
        for u, t, s in items) + "</body></html>"


def article(title, paras, lists=(), junk=True):
    j = ('<script>var tracker = "СЕКРЕТНЫЙ_СКРИПТ";</script><style>.x{}</style><nav>Главная Новости Рецепты Контакты</nav>'
         '<div class="ads-banner">РЕКЛАМА: купите кастрюлю со скидкой 90% прямо сейчас у нас</div>'
         '<div class="share-buttons">Поделиться ВКонтакте Telegram WhatsApp</div>') if junk else ""
    body = "".join(f"<p>{p}</p>" for p in paras)
    for tag, items in lists:
        body += f"<{tag}>" + "".join(f"<li>{i}</li>" for i in items) + f"</{tag}>"
    return (f"<html><head><title>{title}</title></head><body>{j}<header>Шапка сайта</header>"
            f"<article><h1>{title}</h1>{body}</article><aside class='sidebar'>Популярное за неделю</aside>"
            f"<footer>© 2026 Все права защищены</footer></body></html>")


RECIPE_RESULTS = [("https://recipes.example.kz/syrniki", "Сырники классические — пошаговый рецепт",
                   "Творог 500 г, яйцо 1 шт, мука 3 ст. л. Сырники обжаривают на сковороде до румяной корочки."),
                  ("https://food.example.com/cheesecakes", "Как приготовить пышные сырники",
                   "Секрет пышных сырников — сухой творог и немного манки. Сырники обжаривают на среднем огне."),
                  ("https://kitchen.example.org/tvorog", "Сырники из творога на сковороде",
                   "Сырники из творога готовятся за 20 минут: творог, яйцо, мука, сахар.")]
PAGES = {
    "https://recipes.example.kz/syrniki": article("Сырники классические", [
        "Сырники — простой завтрак из творога, который готовится за 20 минут на обычной сковороде.",
        "Главное правило сырников: творог должен быть сухим, иначе тесто расплывётся на сковороде."],
        [("ul", ["Творог 9% — 500 г", "Яйцо — 1 шт", "Мука — 3 ст. л.", "Сахар — 2 ст. л.", "Соль — щепотка"]),
         ("ol", ["Разомните творог вилкой до однородной массы без крупных комков.",
                 "Добавьте яйцо, сахар и соль, перемешайте массу до гладкости.",
                 "Всыпьте муку и замесите мягкое тесто, которое не липнет к рукам.",
                 "Сформируйте небольшие шайбы толщиной около сантиметра и обваляйте в муке.",
                 "Обжарьте сырники на среднем огне по 3 минуты с каждой стороны до румяной корочки."])]),
    "https://food.example.com/cheesecakes": article("Как приготовить пышные сырники", [
        "Секрет пышных сырников в том, что творог протирают через сито и добавляют немного манки.",
        "Сырники лучше жарить на среднем огне под крышкой, тогда они пропекаются внутри и не подгорают.",
        "Подавайте сырники со сметаной, вареньем или мёдом, так завтрак станет ещё вкуснее."]),
    "https://kitchen.example.org/tvorog": article("Сырники из творога", [
        "Если творог влажный, отожмите его через марлю, иначе сырники будут растекаться по сковороде.",
        "Готовые сырники можно заморозить и разогреть в духовке за несколько минут."]),
}
ESSAY_RESULTS = [(f"https://src{i}.example.kz/4day", f"Четырёхдневная рабочая неделя: материал {i}",
                  "Четырёхдневная рабочая неделя: опыт стран, цифры, аргументы сторонников и противников.") for i in range(1, 6)]
ESSAY_PARAS = [
    ["Четырёхдневная рабочая неделя позволяет сотрудникам лучше восстанавливаться и повышает их продуктивность.",
     "В пилотном проекте 2022 года участвовали 61 компания и около 2900 человек, и 92% компаний сохранили новый график.",
     "Однако критики указывают на риск перегрузки: те же задачи приходится выполнять за меньшее время."],
    ["Сторонники считают, что короткая неделя помогает удерживать сотрудников и снижает выгорание.",
     "По данным опроса, число больничных в компаниях-участниках сократилось на 65%.",
     "Тем не менее для больниц, школ и производства с непрерывным циклом такой график создаёт проблемы с покрытием смен."],
    ["Противники опасаются, что малый бизнес не сможет оплатить дополнительных работников при сокращении недели.",
     "В Исландии эксперимент с сокращённой неделей в 2015–2019 годах охватил более 2500 работников.",
     "Эксперимент показал, что продуктивность сохранилась или выросла в большинстве учреждений."],
    ["Экономисты отмечают, что эффект зависит от отрасли: в офисной работе он выше, чем в сфере услуг.",
     "Риск в том, что часть компаний сократит зарплаты пропорционально часам, и работники потеряют доход.",
     "Ряд компаний сообщил о росте выручки на 1,4% за время эксперимента."],
    ["Переход на четырёхдневку требует пересмотра процессов, иначе выгода исчезает уже через несколько месяцев.",
     "Сторонники подчёркивают, что гибкий график даёт работающим родителям больше времени для семьи."],
]
for i, paras in enumerate(ESSAY_PARAS, 1):
    PAGES[f"https://src{i}.example.kz/4day"] = article(f"Четырёхдневная неделя — материал {i}", paras)
MANIFESTO_RESULTS = [(f"https://city{i}.example.kz/clean", f"Чистый город: материал {i}", "Чистый город, раздельный сбор, "
                      "волонтёры и цифры по отходам.") for i in range(1, 4)]
for i, paras in enumerate([
        ["Раздельный сбор отходов позволяет сократить объём мусора на полигонах почти на 40%.",
         "Однако в большинстве дворов до сих пор нет контейнеров для раздельного сбора."],
        ["В 2025 году волонтёры убрали более 300 тонн мусора в парках и на берегах рек.",
         "Чистые общественные пространства повышают доверие жителей и помогают малому бизнесу."],
        ["Проблема в том, что штрафы за выброс мусора в неположенном месте применяются редко.",
         "Данный проект является примером того, как в рамках городской программы осуществляется уборка."]], 1):
    PAGES[f"https://city{i}.example.kz/clean"] = article(f"Чистый город — материал {i}", paras)

WIKI = {
    "Электрический двигатель": "Электри́ческий дви́гатель — электрическая машина, в которой электрическая энергия преобразуется в "
    "механическую. Основу двигателя составляют статор и ротор. Электродвигатели широко применяются в транспорте и "
    "промышленности.\n\n== Принцип действия ==\nВ основу работы двигателя положен закон электромагнитной индукции. Магнитное "
    "поле статора взаимодействует с током в обмотке ротора, и возникает вращающий момент. Ротор вращается, пока к обмоткам "
    "подаётся ток.\n\n== История ==\nПервый электродвигатель с вращательным движением создал Борис Якоби в 1834 году.\n\n"
    "== Примечания ==\nСсылки на источники.",
    "Электромотор (завод)": "Электромотор — завод в городе N, основан в 1954 году. Завод выпускал электромоторы для промышленности, "
    "в 2011 году преобразован в акционерное общество.\n\n== История ==\nЗавод основан в 1954 году.",
    "Пассионарность": "Пассионарность — термин теории этногенеза Льва Гумилёва, означающий избыток биохимической энергии, "
    "толкающий людей к активной деятельности.\n\n== Критика ==\nКонцепция критикуется историками как ненаучная.",
}
WIKT = {"презумпция": "= Русский =\n\n=== Морфологические и синтаксические свойства ===\nпре-зу́мп-ци·я\n\n"
        "=== Семантические свойства ===\n\n==== Значение ====\nфилос. предположение, основанное на вероятности ◆ Пример из книги.\n"
        "юр. предположение, которое признаётся истинным, пока не доказано обратное ◆ Принцип презумпции невиновности.\n\n"
        "==== Синонимы ====\nдопущение\n\n==== Антонимы ====\n—\n\n=== Этимология ===\nПроисходит от лат. praesumptio "
        "«предположение, ожидание».\n\n= Английский =\n==== Значение ====\nчужой раздел"}


def mediawiki(host, p):
    if p.get("list") == "search":
        q = p.get("srsearch", "").lower()
        hits = [t for t in WIKI if any(w[:6] in t.lower() for w in q.split() if len(w) > 3)]
        if "электромотор" in q:                     # like the real API: the factory first, the motor second
            hits = ["Электромотор (завод)", "Электрический двигатель"]
        return {"query": {"search": [{"title": t, "snippet": f"<span>{WIKI[t][:80]}</span>"} for t in hits]}}
    title = p.get("titles", "")
    text = WIKT.get(title) if "wiktionary" in host else WIKI.get(title)
    return {"query": {"pages": [{"title": title, "extract": text}] if text else [{"title": title, "missing": True}]}}


HITS = {"ddg": 0, "startpage": 0, "google": 0, "pages": 0, "urls": []}
MODE = {"ddg": "ok", "delay": 0.0}


async def handler(request: httpx.Request):
    url = str(request.url)
    host = request.url.host
    HITS["urls"].append(url)
    if request.headers.get("cookie"):
        return httpx.Response(400, text="cookie sent")
    if host == "html.duckduckgo.com":
        HITS["ddg"] += 1
        if MODE["delay"]:
            await asyncio.sleep(MODE["delay"])
        if MODE["ddg"] == "429":
            return httpx.Response(429, text="Too Many Requests")
        if MODE["ddg"] == "202":                    # DDG's anti-bot interstitial for datacenter IPs
            return httpx.Response(202, headers={"content-type": "text/html"}, text="<html><body></body></html>")
        if MODE["ddg"] == "captcha":
            return httpx.Response(200, headers={"content-type": "text/html"},
                                  text='<html><body><div class="anomaly-modal">Unfortunately, bots use DuckDuckGo too.</div></body></html>')
        if MODE["ddg"] == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        q = parse_qs(urlsplit(url).query).get("q", [""])[0].lower()
        items = (RECIPE_RESULTS if "сырник" in q else ESSAY_RESULTS if "недел" in q else MANIFESTO_RESULTS if "город" in q else [])
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=ddg_page(items))
    if host == "www.startpage.com":
        HITS["startpage"] += 1
        q = parse_qs(urlsplit(url).query).get("query", [""])[0].lower()
        items = RECIPE_RESULTS if "сырник" in q else []
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=sp_page(items))
    if host == "api.search.brave.com":
        HITS["brave"] = HITS.get("brave", 0) + 1
        HITS["brave_tok"] = request.headers.get("x-subscription-token")
        if MODE.get("brave") == "429":
            return httpx.Response(429, json={"error": "rate"})
        q = request.url.params.get("q", "")
        return httpx.Response(200, json={"web": {"results": [
            {"title": "Плов в <strong>казане</strong>", "url": "https://recipes.example.kz/plov", "description": f"Рецепт: {q}"}]}})
    if host in ("tengrinews.kz", "www.inform.kz", "orda.kz", "kursiv.media"):
        HITS["feeds"] = HITS.get("feeds", 0) + 1
        items = "".join(f"<item><title>{t}</title><link>https://{host}/news/{n}</link><description>{d}</description>"
                        f"<pubDate>Tue, 15 Dec 2026 10:0{n}:00 +0600</pubDate></item>" for n, (t, d) in enumerate([
                            ("Мажилис одобрил поправки о защите прав потребителей", "Депутаты приняли закон о возврате товаров."),
                            ("В Астане открыли новый парк", "Парк площадью 12 гектаров открыт для горожан."),
                            ("Курс тенге укрепился", "Национальный банк сообщил о курсе.")]))
        return httpx.Response(200, headers={"content-type": "application/rss+xml; charset=utf-8"},
                              text=f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>{items}</channel></rss>')
    if host.endswith("wikipedia.org") or host.endswith("wiktionary.org"):
        HITS["mw"] = HITS.get("mw", 0) + 1
        HITS["mw_ua"] = request.headers.get("user-agent", "")
        return httpx.Response(200, json=mediawiki(host, dict(request.url.params)))
    if host == "www.google.com":
        HITS["google"] += 1
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<html><body></body></html>")
    if host == "big.example.kz":
        async def gen():
            for _ in range(64):                    # 64 × 16 KB = 1 MB offered, the reader must stop at 200 KB
                HITS["chunks"] = HITS.get("chunks", 0) + 1
                yield b"<p>" + "Текст большой страницы для проверки лимита. ".encode() * 300 + b"</p>"
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=gen())
    if host == "redirect.example.kz":
        return httpx.Response(302, headers={"location": "http://127.0.0.1:8000/api/admin"})
    page = PAGES.get(url)
    if page:
        HITS["pages"] += 1
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=page)
    return httpx.Response(404, text="nf")


ws._transport = httpx.MockTransport(handler)


def reset():
    ws._rest_until.clear()
    MODE.update(ddg="ok", delay=0.0)


# ================================================================ (1) web cascade, extraction, cache, Single-Flight
print("-- web_search")
reset()
r = asyncio.run(ws.search("рецепт сырников из творога, мой телефон +7 701 123 45 67", "ru"))
check("search: DDG HTML parsed, the ad result skipped, redirect links unwrapped",
      r["engine"] == "ddg" and [x["url"] for x in r["results"]] == [u for u, _, _ in RECIPE_RESULTS], r)
check("Zero-PII: the phone number never left the server (query scrubbed, placeholders dropped)",
      not any("701" in u or "123" in u for u in HITS["urls"]) and "[" not in r["query"], r["query"])
r2 = asyncio.run(ws.search("рецепт сырников из творога, мой телефон +7 701 123 45 67", "ru"))
check("cache: the same query is served from data/search_cache.db (no new engine request)", r2["cached"] and HITS["ddg"] == 1)
con = sqlite3.connect(os.environ["SEARCH_CACHE_DB"])
row = con.execute("SELECT body, expires FROM cache WHERE kind = 'search'").fetchone()
mode = con.execute("PRAGMA journal_mode").fetchone()[0]
con.close()
plain_len = len(json.dumps({k: r[k] for k in ("query", "engine", "results")}, ensure_ascii=False).encode())
check("cache: SQLite WAL, the body is a zstandard frame and smaller than the JSON",
      mode == "wal" and row[0][:4] == b"\x28\xb5\x2f\xfd" and len(row[0]) < plain_len, (mode, row[0][:4], len(row[0]), plain_len))
check("TTL: 7 days for a recipe, 6 hours for news / politics",
      6.9 * 86400 < row[1] - time.time() <= 7 * 86400 and ws.ttl_for("новости выборы в мажилис") == 6 * 3600
      and ws.ttl_for("как испечь хлеб") == 7 * 86400)

reset()
MODE["delay"] = 0.3
n0 = HITS["ddg"]


async def twins():
    return await asyncio.gather(ws.search("сырники без муки", "ru"), ws.search("сырники без муки", "ru"),
                                ws.search("сырники без муки", "ru"))


tw = asyncio.run(twins())
check("Single-Flight: three simultaneous identical searches -> ONE engine request, same results",
      HITS["ddg"] - n0 == 1 and tw[0]["results"] == tw[1]["results"] == tw[2]["results"] and tw[0]["results"], HITS["ddg"] - n0)

for why in ("429", "202", "captcha", "timeout"):
    reset()
    MODE["ddg"] = why
    sp0 = HITS["startpage"]
    r = asyncio.run(ws.search(f"сырники рецепт {why}", "ru"))
    check(f"cascade: DDG {why} -> Startpage answers" + (" and DDG is rested (no captcha solving)" if why != "timeout" else ""),
          r["engine"] == "startpage" and HITS["startpage"] - sp0 == 1 and r["results"]
          and ((ws._rest_until.get("ddg", 0) > time.monotonic()) == (why != "timeout")), r.get("engine"))
reset()
MODE["ddg"] = "429"
r = asyncio.run(ws.search("ничего не найдётся тут", "ru"))
check("cascade: every engine empty / refused -> an honest empty answer, nothing cached",
      r["engine"] is None and r["results"] == [] and HITS["google"] >= 1)

reset()
p = asyncio.run(ws.fetch_page("https://recipes.example.kz/syrniki"))
check("extract: scripts, styles, nav, ads, share blocks, header/footer removed before the text is taken",
      p and "СЕКРЕТНЫЙ_СКРИПТ" not in p["text"] and "РЕКЛАМА" not in p["text"] and "Поделиться" not in p["text"]
      and "Все права защищены" not in p["text"] and "Главная Новости" not in p["text"], p and p["text"][:300])
check("extract: the main content survives (paragraphs + list items)",
      p and "Разомните творог" in p["text"] and "Творог 9% — 500 г" in p["text"] and p["title"] == "Сырники классические")
HITS["chunks"] = 0
big = asyncio.run(ws.fetch_page("https://big.example.kz/page"))
check("stream cap: a 1 MB page is cut at 200 KB — the rest is never read", HITS["chunks"] <= 14 and big is not None
      and len(big["text"].encode()) <= ws.PAGE_CAP, HITS["chunks"])


async def guarded():
    ok1 = await ws._safe_url("http://127.0.0.1/admin")
    ok2 = await ws._safe_url("https://user:pw@example.kz/")
    ok3 = await ws._safe_url("file:///etc/passwd")
    ok4 = await ws._safe_url("https://example.kz:8443/")
    return ok1, ok2, ok3, ok4


saved, ws._transport = ws._transport, None
real_guard = asyncio.run(guarded())
ws._transport = saved
check("SSRF guard: loopback, credentials in URL, file://, non-standard ports are refused", real_guard == (False, False, False, False),
      real_guard)
red = asyncio.run(ws.fetch_page("https://redirect.example.kz/go"))
check("SSRF guard: a redirect to an internal port is not followed", red is None)
check("PRF: key terms of the first snippets that are not in the query",
      "творог" in " ".join(ws.prf_terms("рецепт сырников", [{"title": t, "snippet": s} for _, t, s in RECIPE_RESULTS])))

# ---------------------------------------------------------------- Brave API + RSS at the head of the cascade
print("-- web_search: Brave API + RSS")
reset()
saved_engines, saved_key = ws.ENGINES, ws.BRAVE_KEY
ws.ENGINES, ws.BRAVE_KEY = ["brave", "rss", "ddg"], "test-brave-token-123"
HITS["urls"].clear()
d0 = HITS["ddg"]
r = asyncio.run(ws.search("плов в казане", "ru"))
check("Brave API first: official endpoint, the key only in the X-Subscription-Token header, tags stripped",
      r["engine"] == "brave" and HITS.get("brave_tok") == "test-brave-token-123" and r["results"][0]["title"] == "Плов в казане"
      and not any("test-brave-token" in u for u in HITS["urls"]) and HITS["ddg"] == d0, r)
MODE["brave"] = "429"
r = asyncio.run(ws.search("поправки о защите прав потребителей мажилис", "ru"))
check("quota / 429 at Brave -> open RSS feeds answer (lemma match), Brave rested",
      r["engine"] == "rss" and r["results"] and "потребител" in r["results"][0]["title"]
      and ws._rest_until.get("brave", 0) > time.monotonic() and HITS["ddg"] == d0, r)
f0 = HITS["feeds"]
r = asyncio.run(ws.search("новый парк в астане открыли", "ru"))
check("RSS: feeds are cached 30 min in search_cache.db (no refetch for the next query)",
      r["engine"] == "rss" and HITS["feeds"] == f0 and "парк" in r["results"][0]["title"].lower(), (r, HITS["feeds"] - f0))
con = sqlite3.connect(os.environ["SEARCH_CACHE_DB"])
fe = con.execute("SELECT expires FROM cache WHERE kind = 'feed'").fetchall()
con.close()
check("RSS: four feeds, TTL 30 min, zstd rows", len(fe) == 4 and all(25 * 60 < e[0] - time.time() <= 30 * 60 for e in fe), fe)
ws.BRAVE_KEY = ""
reset()
r = asyncio.run(ws.search("сырники без муки и манки рецепт", "ru"))
check("no key: Brave skipped, RSS has nothing relevant -> the next engine of the cascade",
      r["engine"] == "ddg" and HITS.get("brave", 0) >= 1, r.get("engine"))
check("RSS match needs shared content lemmas (no random news for a recipe)",
      ws.rss_match("рецепт сырников", [{"title": "Курс тенге укрепился", "snippet": "Нацбанк", "url": "https://x.kz/1"}], 5) == [])
ws.ENGINES, ws.BRAVE_KEY = saved_engines, saved_key
MODE.pop("brave", None)

# ================================================================ (2) household / cooking web answer through the router
print("-- agent: household web search")
reset()
st = pe.new_state("ru")
d = agent.route(st, "Как приготовить сырники из творога?")
check("router: a cooking question with no legal signal -> web", d["mode"] == "web", d)
check("router: a news question («что нового …») -> web", agent.route(pe.new_state("ru"), "Что нового с курултаем: миграция и энергетика?")["mode"] == "web")
for q in ("Врач в поликлинике нагрубил мне", "Как правильно оформить расписку о займе?", "Я в смятении",
          "задерживают зарплату уже 2 месяца", "что делать дальше?", "Меня оштрафовали за парковку"):
    check(f"router: «{q}» stays legal", agent.route(pe.new_state("ru"), q)["mode"] == "legal")
t0 = time.perf_counter()
res = agent.step(st, "Как приготовить сырники из творога?", "ru")
web_ms = (time.perf_counter() - t0) * 1000
check("web answer: the AI marking line first (Art. 21 of Law No. 230-VIII)", res["reply"].startswith(sy.MARK["ru"]), res["reply"][:120])
check("web answer: «Что понадобится» from the ingredient lines + numbered steps in the source order",
      "Что понадобится:" in res["reply"] and "Творог 9% — 500 г" in res["reply"] and "Как делать:" in res["reply"]
      and res["reply"].index("Разомните творог") < res["reply"].index("Обжарьте сырники"), res["reply"])
check("web answer: source cards (type=source) + «Источники» with links, no ads",
      res["cards"] and all(c["type"] == "source" and c["url"].startswith("https://") for c in res["cards"])
      and "Источники:" in res["reply"] and "кастрюлю" not in res["reply"])
check("contract: {reply, cards, options, draft} + history has the user turn and the answer",
      set(res) == {"reply", "cards", "options", "draft"} and st["history"][-2]["r"] == "u" and st["history"][-1]["t"] == res["reply"])
check("legal state untouched by a web turn (no subject / episode opened)", not st.get("subject") and not st.get("episodes"))
print(f"   web answer (mock network, cold): {web_ms:.0f} ms")

# ================================================================ (3) essay / manifesto (Референт-соавтор)
print("-- synthesizer: essay + manifesto")
reset()
st = pe.new_state("ru")
check("router: an essay request -> essay", agent.route(st, "Напиши эссе о четырёхдневной рабочей неделе")["mode"] == "essay")
res = agent.step(st, "Напиши эссе о четырёхдневной рабочей неделе", "ru")
ess = (res["draft"] or {}).get("text", "")
heads = ["Введение", "Тезис", "Антитезис", "Синтез", "Вывод"]
check("essay: the frame «Введение -> Тезис -> Антитезис -> Синтез -> Вывод» in this order",
      all(h in ess for h in heads) and [ess.index(h + "\n") for h in heads] == sorted(ess.index(h + "\n") for h in heads), ess[:600])
check("essay: 4–5 deep sources fetched and cited [n]", len({c["url"] for c in res["cards"]}) >= 4 and "[4]" in ess, len(res["cards"]))
th = ess.split("Тезис\n", 1)[1].split("Антитезис", 1)[0]
an = ess.split("Антитезис\n", 1)[1].split("Синтез", 1)[0]
check("argument mining: «за» in the thesis, «против» in the antithesis, facts with numbers kept",
      ("позволяет" in th or "помогает" in th or "Сторонники" in th) and ("риск" in an.lower() or "критики" in an.lower()
                                                                         or "противники" in an.lower())
      and any(x in ess for x in ("92%", "65%", "2900", "2500", "1,4%")), (th, an))
check("essay: in the draft box (copy button) and marked", ess.startswith(sy.MARK["ru"]) and res["draft"]["kind"] == "essay")

res = agent.step(pe.new_state("ru"), "Манифест Arnur о чистом городе", "ru")
man = (res["draft"] or {}).get("text", "")
check("manifesto («Arnur»): house contrasts «Не … — а …» and short numbered theses",
      res["draft"] and res["draft"]["kind"] == "manifesto" and sum(c in man for c in sy.CONTRASTS["ru"]) >= 2
      and "1. " in man, man)
check("manifesto: no officialese (является / в рамках / осуществляется / данный)",
      not any(w in man.lower() for w in ("является", "в рамках", "осуществля", "данный ")), man)
check("plain(): канцелярит rewritten, clichés cut",
      sy.plain("На сегодняшний день данный проект важен в целях развития") == "Сегодня этот проект важен для развития"
      and "ни для кого не секрет" not in sy.plain("Ни для кого не секрет, что город грязный").lower())

# ================================================================ (4) memory graph + Multi-Agent Split + fixation axiom
print("-- memory graph / multi-agent")
fr = mg.split_agents("Продавец нагрубил мне при возврате, а охранник толкнул меня и устно отказал принять претензию")
check("split: two actors, each with their own acts and modalities",
      [f["word"] for f in fr] == ["продавец", "охранник"] and "insult" in fr[0]["acts"] and "violence" in fr[1]["acts"]
      and "unrecorded" in fr[1]["mod"] and "aggravated" in fr[1]["mod"] and mg.several_agents(fr), fr)
one = mg.split_agents("Врач в поликлинике нагрубил мне и отказал в приёме")
check("split: one actor with two acts is NOT several agents", len(one) == 1 and not mg.several_agents(one), one)
check("modalities: unrecorded / documented / aggravated for any subject",
      mg.modalities("начальник сказал на словах, что премии не будет") == ["unrecorded"]
      and "documented" in mg.modalities("пришло письмо с отказом") and "aggravated" in mg.modalities("угрожал при ребёнке"))
check("turn classifier: meta / emotion / question / fact",
      [mg.turn_kind(x) for x in ("спасибо, понятно", "мне страшно", "сколько ждать ответа?", "продавец нагрубил")]
      == ["meta", "emotion", "question", "fact"])

if pe.db_ready():
    st = pe.new_state("ru")
    res = pe.step(st, "Продавец нагрубил мне при возврате, а охранник толкнул меня и устно отказал принять претензию", "ru")
    check("compound dispute: individual liability, both actors qualified with a norm each",
          "Ответственность индивидуальная" in res["reply"] and "Продавец —" in res["reply"] and "Охранник —" in res["reply"]
          and len(res["cards"]) >= 2, res["reply"])
    check("compound dispute: the oral refusal -> the written-fixation axiom (eOtinish / заявление / аудио-видео)",
          "письменно" in res["reply"] and ("аудио" in res["reply"] or "видео" in res["reply"]), res["reply"])
    check("compound dispute: violence marked as aggravating", "отягчает" in res["reply"])
    g = mg.nodes(st)
    check("graph: [Subject -> Action -> Modality -> Norm] nodes inside the state, no free text",
          {("продавец", "insult"), ("охранник", "violence")} <= {(n["who"], n["act"]) for n in g}
          and any(n["norm"] for n in g) and all(len(json.dumps(n, ensure_ascii=False)) < 160 for n in g), g)
    res = pe.step(st, "там был другой сотрудник, он смеялся", "ru")
    check("inside the case: «другой человек» keeps the episode (no reset)", "остаёмся в вопросе" in res["reply"]
          and len(st.get("episodes") or []) == 1, res["reply"][:200])

    st = pe.new_state("ru")
    pe.step(st, "Врач в поликлинике нагрубил мне", "ru")
    res = pe.step(st, "врач устно отказал выдать направление", "ru")
    check("fixation axiom outside state bodies: a doctor's oral refusal -> written application first",
          "только на словах" in res["reply"] and "письменн" in res["reply"] and st["facts"].get("oral_only"), res["reply"][:300])
    ts = []
    for i in range(30):
        ts.append(mg.update(st, f"сосед снова устно угрожал мне, а его жена накричала, эпизод {i}")["ms"])
    ts.sort()
    check("graph update: median ≤ 2 ms on a long conversation, ≤ 60 nodes kept", ts[15] <= 2.0 and len(st["g"]["n"]) <= 60,
          (ts[15], len(st["g"]["n"])))
    print(f"   graph update: median {ts[15]:.3f} ms, max {ts[-1]:.3f} ms")

    hit = pe.unit_in_article("uk", "190", "мошенничество в крупном размере", "ru", "2.")
    card = pe.norm_card(hit, "ru") if hit else None
    check("lead-in expansion: ст. 190 п. 2 УК ends with «:» -> the next sub-points are added (≤ ~320 chars)",
          card and hit["text"].rstrip().endswith(":") and card["quote"].count("\n") >= 1
          and len(card["quote"]) - len(hit["text"]) <= 340, card and card["quote"])
    hit = pe.unit_in_article("gk", "960", "доверенность", "ru")
    card = pe.norm_card(hit, "ru") if hit else None
    check("lead-in expansion: ст. 960 ГК short / colon point gets its continuation",
          card and (len(hit["text"]) >= 110 and not hit["text"].rstrip().endswith(":") or card["quote"] != hit["text"]),
          card and card["quote"])
    st = pe.new_state("ru")
    res = pe.step(st, "Полиция не реагирует на моё заявление, участковый бездействует уже месяц", "ru")
    check("APPK priority: a general complaint about the police -> the first norm is from the APPK RK",
          res["cards"] and res["cards"][0]["code"] == "appk", [c.get("ref") for c in res["cards"]])
    st = pe.new_state("ru")
    res = pe.step(st, "Меня оштрафовали за превышение скорости, протокол составили неправильно", "ru")
    check("…a dispute over a fine stays with the KoAP (no APPK pushed first)",
          not res["cards"] or res["cards"][0]["code"] != "appk", [c.get("ref") for c in res["cards"]])
    dr = pe.template("complaint_general", st, "ru")
    check("draft closing line: «Сформировано автоматически (Закон РК № 230-VIII). Проверьте даты, номера и суммы…»",
          dr["text"].rstrip().endswith("Сформировано автоматически (Закон РК № 230-VIII). Проверьте даты, номера и суммы перед отправкой.")
          and "без ИИ" not in dr["text"])
else:
    skip("compound dispute / fixation / lead-in expansion / graph on a real case", "codes_rk.db not found")

import pilot_appk as ap  # noqa: E402
f = ap._facts()
f.update(application="Прошу выдать справку о составе семьи.", answer=None, date_app="2026-11-12", no_answer=True)
dtext = ap.build_draft(f, ap.analyze(f, "ru"), "ru")["text"]
check("APPK draft: the new closing line, no «без ИИ»", "Сформировано автоматически (Закон РК № 230-VIII)" in dtext
      and "без ИИ" not in dtext)

# ================================================================ (4b) V2.1: semantic tactics, the brain pipeline
print("-- tactics / brain")
from engine import brain, knowledge_sources as ks, tactics  # noqa: E402
import inspect  # noqa: E402
src = inspect.getsource(pe)
check("tactics: no hand-written police rule left in pilot_engine (no _GOV_COMPLAINT regex)", "_GOV_COMPLAINT" not in src)
check("tactics: the prototypes name no agency (полиция / акимат / налоговая …) — the predicate decides",
      not any(a in " ".join(sum(tactics.PROTO.values(), [])).lower() for a in ("полиц", "акимат", "налогов", "участков", "госорган")))
pairs = [("Полиция оштрафовала меня на месте, протокол составили неправильно", "coercion"),
         ("Полиция молчит по моему заявлению уже месяц", "inaction"),
         ("Акимат не отвечает на моё заявление", "inaction"),
         ("Налоговая проигнорировала обращение и ничего не ответила", "inaction"),
         ("Продавец не вернул деньги за сломанный телефон", "property")]
got = [tactics.classify(t)[0] for t, _ in pairs]
check("tactics: «полиция оштрафовала» -> coercion, «полиция / акимат / налоговая молчит» -> inaction, money -> property",
      got == [w for _, w in pairs], list(zip(got, [w for _, w in pairs])))
st = pe.new_state("ru")
r_fine = pe.step(st, "Полиция оштрафовала меня на месте, протокол составили неправильно", "ru")
st = pe.new_state("ru")
r_quiet = pe.step(st, "Полиция молчит по моему заявлению уже месяц", "ru")
check("tactics in the reply: a fine -> remarks in the protocol; police silence -> written record + art. 76 / 91 APPK, no protocol advice",
      "протокол" in r_fine["reply"] and "ст. 76" in r_quiet["reply"] and "ст. 91" in r_quiet["reply"]
      and "Ничего не подписывайте" not in r_quiet["reply"] and st.get("tactic") == "inaction", r_quiet["reply"][:400])
st = pe.new_state("ru")
r_ak = pe.step(st, "Акимат уже месяц не отвечает на моё заявление о ремонте дороги", "ru")
check("tactics: the same inaction tactic for an akimat without any agency-specific code",
      "АППК" in r_ak["reply"] and "Ничего не подписывайте" not in r_ak["reply"], r_ak["reply"][:300])

def prof(t, st=None):
    return brain.understand(st or pe.new_state("ru"), t)["profile"]

cases = {"Здарова": "chat", "Сәлем!": "chat", "Привет, как дела?": "chat", "Кто ты?": "self", "Как ты устроен?": "self",
         "Что значит слово презумпция?": "dict", "Что означает пассионарность": "dict", "Как устроен электромотор?": "wiki",
         "Что нового в Казахстане?": "news", "Напиши эссе о пользе чтения": "essay",
         "Работодатель не платит зарплату два месяца": "legal", "Как приготовить сырники из творога?": "howto"}
got = {t: prof(t) for t in cases}
check("brain.understand: greeting / self / dictionary / encyclopedia / news / essay / legal / how-to profiles",
      got == cases, {t: (g, cases[t]) for t, g in got.items() if g != cases[t]})
check("ks.dictionary_word / topic_words", ks.dictionary_word("Что значит слово «презумпция»?") == "презумпция"
      and ks.topic_words("Как устроен электромотор?") == "электромотор", (ks.dictionary_word("Что значит слово «презумпция»?"),
                                                                           ks.topic_words("Как устроен электромотор?")))
st = pe.new_state("ru")
r = agent.step(st, "Здарова", "ru")
check("dialogue: «Здарова» -> a live greeting + what Khalen AI can do + starter chips, never «не нашёл норм»",
      "норм" not in r["reply"].lower() and "Khalen AI" in r["reply"] and len(r["options"]) >= 3 and not r["cards"], r["reply"][:300])
r = agent.step(st, "спасибо", "ru")
check("dialogue: thanks -> a short human answer", "ожалуйста" in r["reply"] or "Рад" in r["reply"], r["reply"])
st = pe.new_state("ru")
r = agent.step(st, "Кто ты?", "ru")
check("self: «Кто ты?» -> an answer from the platform docs (golden library / khalen_ai.md), marked, khalen-k.com card",
      r["reply"].startswith(sy.MARK["ru"]) and "Khalen AI — когнитивный ИИ" in r["reply"] and r["cards"]
      and r["cards"][0]["site"] == "khalen-k.com"
      and r["options"], r["reply"][:300])
reset()
HITS["mw"] = 0
st = pe.new_state("ru")
r = agent.step(st, "Что значит слово презумпция?", "ru")
check("dictionary: meanings + synonyms + etymology from Wiktionary, CC BY-SA card, the English section ignored",
      "предположение" in r["reply"] and "допущение" in r["reply"] and "praesumptio" in r["reply"] and "чужой раздел" not in r["reply"]
      and r["cards"] and r["cards"][0]["url"].startswith("https://ru.wiktionary.org/") and "CC BY-SA" in r["cards"][0]["ref"]
      and any("Синонимы" in o for o in r["options"]), r["reply"][:500])
check("MediaWiki: an honest User-Agent with the site URL, the query PII-free", "khalen-k.com" in HITS.get("mw_ua", ""))
n0 = HITS["mw"]
r2 = agent.step(pe.new_state("ru"), "Что значит слово презумпция?", "ru")
check("MediaWiki cache: the repeated word is served from search_cache.db (no new API request)", HITS["mw"] == n0 and r2["reply"] == r["reply"])
st = pe.new_state("ru")
r = agent.step(st, "Как устроен электромотор?", "ru")
check("encyclopedia: «Как устроен электромотор?» -> Wikipedia extract (stator / rotor / induction), marked, licensed source card",
      r["reply"].startswith(sy.MARK["ru"]) and ("статор" in r["reply"] or "индукци" in r["reply"]) and r["cards"]
      and "wikipedia.org" in r["cards"][0]["url"] and "CC BY-SA" in r["cards"][0]["ref"] and "Примечания" not in r["reply"], r["reply"][:500])
check("encyclopedia: an article with a bracket qualifier the question did not ask for («(завод)») is not the lead",
      "завод" not in r["reply"].split("Источники")[0].split("Главное")[0], r["reply"][:300])
check("encyclopedia: smart chips = the article's own sections (deepening sub-questions)",
      "Электрический двигатель: Принцип действия" in r["options"], r["options"])
r = agent.step(st, "Электрический двигатель: Принцип действия", "ru")
check("chip «Статья: Раздел» -> that section of the article", "вращающий момент" in r["reply"] or "индукци" in r["reply"], r["reply"][:300])
r = agent.step(pe.new_state("ru"), "Что такое квазиобъектность гиперборейцев?", "ru")
check("honest miss: no source -> names the boundary, asks back, no invented text, no source cards",
      "граница" in r["reply"] and "?" in r["reply"] and not r["cards"], r["reply"][:200])
saved_engines = ws.ENGINES
ws.ENGINES = ["rss", "ddg"]
st = pe.new_state("ru")
r = agent.step(st, "Что нового в Казахстане?", "ru")
ws.ENGINES = saved_engines
check("news: RSS contour, neutral digest with source cards", r["cards"] and any("tengrinews" in c["url"] or "inform" in c["url"]
                                                                            or "orda" in c["url"] or "kursiv" in c["url"] for c in r["cards"]),
      r["reply"][:300])

# ================================================================ (5) /api/pilot/step contract through the real ASGI app
print("-- /api/pilot/step")
import app  # noqa: E402,F401  (the router is mounted by app)
app._init_db()


async def call(body):
    raw = json.dumps(body).encode()
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
             "path": "/api/pilot/step", "raw_path": b"/api/pilot/step", "query_string": b"", "root_path": "",
             "client": ("127.0.0.1", 1), "server": ("test", 80),
             "headers": [(b"host", b"test"), (b"content-type", b"application/json")]}
    out = {"body": b"", "status": 0}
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
    return out["status"], json.loads(out["body"] or b"{}")


reset()
import crypto_state as cs  # noqa: E402
cs.init_db()
key = cs.new_key()
s, j = asyncio.run(call({"key": key, "message": "Как приготовить сырники из творога?", "lang": "ru"}))
check("POST /api/pilot/step (web turn): 200 and the same keys as a legal turn",
      s == 200 and {"sid", "history", "reply", "cards", "options", "quick_replies", "draft", "pii_hidden", "stored_bytes"} <= set(j)
      and j["reply"].startswith(sy.MARK["ru"]) and j["cards"][0]["type"] == "source", (s, list(j)[:12]))
s2, j2 = asyncio.run(call({"sid": j["sid"], "key": key, "message": "спасибо, понятно", "lang": "ru"}))
check("…the next turn of the same encrypted session goes on (legal engine, history kept)",
      s2 == 200 and len(j2["history"]) == len(j["history"]) + 2 and j2["history"][1]["t"] == "Как приготовить сырники из творога?")

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all stage 2 checks passed'}")
raise SystemExit(1 if fails else 0)
