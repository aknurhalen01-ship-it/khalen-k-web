"""RSS of the backend process with the V2.0 engine warm (Linux: /proc/self/status VmRSS / VmHWM).

    AI_ENGINE=local venv/bin/python engine/measure_rss.py [rounds]

Stages: interpreter -> `import app` (the whole FastAPI backend, as uvicorn loads it) -> pymorphy3 -> rubert-tiny2
INT8 session -> a workload (APPC analyses on synthetic texts + hybrid code searches over codes_rk.db, if present).
Prints the current and the PEAK resident set after each stage. Run it under the same cgroup limit as the service:
    systemd-run --scope -p MemoryMax=750M --quiet <python> engine/measure_rss.py"""
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def mem() -> tuple[float, float]:
    vals = {}
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith(("VmRSS:", "VmHWM:")):
                k, v = line.split(":")
                vals[k] = int(v.split()[0]) / 1024
    return vals["VmRSS"], vals["VmHWM"]


def stage(name, t0):
    rss, hwm = mem()
    print(f"{name:<48} RSS {rss:7.1f} MB   peak {hwm:7.1f} MB   {time.perf_counter() - t0:6.2f} s", flush=True)


def main(rounds: int = 20):
    t0 = time.perf_counter()
    stage("python interpreter", t0)
    tmp = tempfile.mkdtemp()
    os.environ.setdefault("KHALEN_DB", os.path.join(tmp, "m.db"))
    for k, v in {"JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64, "CONTACT_SALT": "c" * 64, "AI_ENGINE": "local",
                 "SOS_PHOTO_DIR": os.path.join(tmp, "p"), "GEOIP_PATH": "/nonexistent.mmdb"}.items():
        os.environ.setdefault(k, v)
    import app  # noqa: F401
    stage("import app (FastAPI backend)", t0)
    from engine import appk_local, embedder, search, text
    text.warm()
    stage("+ pymorphy3 (ru dictionaries)", t0)
    embedder.warm()
    stage("+ rubert-tiny2 INT8 ONNX session", t0)
    import pilot_engine
    app_txt = ("Прошу:\n1) выдать справку об отсутствии задолженности;\n2) разъяснить основания начисления пени;\n"
               "3) провести сверку платежей и устранить ошибку в лицевом счёте.") * 3
    ans = ("На ваше обращение сообщаем следующее. Информация о начислениях размещена на портале.\n\n"
           "Оснований для выдачи справки не имеется. Сверка будет проведена при наличии возможности.") * 3
    meta = {"target_type": "complaint", "appeal_date": "2026-11-12", "response_date": "2026-12-10"}
    lat = []
    for i in range(rounds):
        t = time.perf_counter()
        appk_local.run(app_txt + f" Вариант {i}.", ans + f" Исх. {i}.", meta, "ru")
        lat.append(time.perf_counter() - t)
    stage(f"+ {rounds} APPC analyses (cache-cold texts)", t0)
    print(f"   analysis latency: median {sorted(lat)[len(lat) // 2] * 1000:.0f} ms, max {max(lat) * 1000:.0f} ms")
    if pilot_engine.db_ready():
        qs = ["работодатель не платит зарплату", "соседи затопили квартиру", "врач нагрубил в поликлинике",
              "коллекторы звонят ночью", "продавец не возвращает деньги за брак", "акимат не ответил на обращение"]
        lat = []
        for i in range(rounds):
            t = time.perf_counter()
            search.search(qs[i % len(qs)] + f" {i}", None, "ru", k=5)
            lat.append(time.perf_counter() - t)
        stage(f"+ {rounds} hybrid searches (FTS5 top-60 + rerank)", t0)
        print(f"   search latency: median {sorted(lat)[len(lat) // 2] * 1000:.0f} ms, max {max(lat) * 1000:.0f} ms")
    stage2(rounds, t0)
    print(f"embedding cache entries: {len(embedder.get()._cache)}")


def stage2(rounds: int, t0) -> None:
    """V2.0 stage 2 workload: pilot dialogues through the agent (Multi-Agent Split, fixation axiom, memory graph) and
    web / essay / manifesto answers over synthetic ~200 KB pages (a mock transport: no real network, same parsing)."""
    import asyncio
    import httpx
    import pilot_engine
    from engine import agent, web_search
    os.environ.setdefault("SEARCH_CACHE_DB", os.path.join(tempfile.mkdtemp(), "sc.db"))
    web_search.CACHE_DB = os.environ["SEARCH_CACHE_DB"]
    para = ("Сторонники считают, что новый подход позволяет экономить до 30% времени и помогает людям. "
            "Однако критики указывают на риск ошибок и проблемы для малого бизнеса в первые 2 года. ")

    def page(i):
        body = "".join(f"<p>{para} Абзац {i}.{k}.</p>" for k in range(700))         # ~ 250 KB, capped at 200 KB
        return (f"<html><head><title>Материал {i}</title><script>{'x' * 5000}</script></head><body><nav>меню</nav>"
                f"<article>{body}</article><div class='ads'>реклама</div></body></html>")

    def handler(request):
        host = request.url.host
        if host == "html.duckduckgo.com":
            q = request.url.params.get("q", "")
            items = "".join(f'<div class="result"><a class="result__a" href="https://s{n}.example.kz/{abs(hash(q)) % 997}">'
                            f'Материал {n}</a><a class="result__snippet">{para[:120]}</a></div>' for n in range(1, 6))
            return httpx.Response(200, headers={"content-type": "text/html"}, text=f"<html><body>{items}</body></html>")
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=page(host))

    web_search._transport = httpx.MockTransport(handler)
    dialog = ["Продавец нагрубил мне при возврате, а охранник толкнул меня и устно отказал принять претензию",
              "у меня есть видео", "что делать дальше?", "там был другой сотрудник, он смеялся"]
    lat = []
    for i in range(rounds if pilot_engine.db_ready() else 0):
        st = pilot_engine.new_state("ru")
        for msg in dialog:
            t = time.perf_counter()
            agent.step(st, msg, "ru")
            lat.append(time.perf_counter() - t)
    if lat:
        stage(f"+ {rounds} pilot dialogues x {len(dialog)} turns (agents, graph)", t0)
        print(f"   pilot turn latency: median {sorted(lat)[len(lat) // 2] * 1000:.0f} ms, max {max(lat) * 1000:.0f} ms")
    lat = []
    for i in range(rounds):
        st = pilot_engine.new_state("ru")
        t = time.perf_counter()
        agent.step(st, f"Как приготовить плов в казане, вариант {i}?", "ru")
        lat.append(time.perf_counter() - t)
    stage(f"+ {rounds} web answers (3 pages x 200 KB, selectolax)", t0)
    print(f"   web answer latency (mock network): median {sorted(lat)[len(lat) // 2] * 1000:.0f} ms, max {max(lat) * 1000:.0f} ms")
    lat = []
    for i in range(rounds):
        st = pilot_engine.new_state("ru")
        t = time.perf_counter()
        agent.step(st, (f"Напиши эссе о четырёхдневной рабочей неделе, вариант {i}" if i % 2 else
                        f"Манифест Arnur о чистом городе, вариант {i}"), "ru")
        lat.append(time.perf_counter() - t)
    stage(f"+ {rounds} essays / manifestos (5 sources each)", t0)
    print(f"   essay latency (mock network): median {sorted(lat)[len(lat) // 2] * 1000:.0f} ms, max {max(lat) * 1000:.0f} ms")
    asyncio.run(asyncio.sleep(0))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
