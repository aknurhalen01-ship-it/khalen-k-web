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
    print(f"embedding cache entries: {len(embedder.get()._cache)}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 20)
