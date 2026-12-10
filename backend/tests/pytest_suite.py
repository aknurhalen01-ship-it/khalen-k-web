"""Runs every Khalen K self-test script under pytest (each script is a standalone suite with its own
throw-away database): python -m pytest -q backend/tests/pytest_suite.py

Every suite runs with KHALEN_DB / SOS_PHOTO_DIR pointing into a fresh temp dir, and the last check
verifies that the PRODUCTION photo folder was not touched by any test (the tests run on the live
server during update.sh)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

import _paths  # noqa: E402  (backend/ on sys.path)

HERE = os.path.dirname(os.path.abspath(__file__))
SUITES = ["test_pii", "test_google", "test_username", "test_admin", "test_messages", "test_sleep", "test_sos",
          "test_photos", "test_reports", "test_telegram", "test_access", "test_legal", "test_security", "test_register",
          "test_family_sos", "test_seo", "test_smas", "test_modules"]
PROD_PHOTOS = "/opt/khalen-k/data/sos_photos"


def _snapshot(path):
    if not os.path.isdir(path):
        return None
    return sorted((n, os.path.getsize(os.path.join(path, n))) for n in os.listdir(path))


BEFORE = _snapshot(PROD_PHOTOS)


@pytest.mark.parametrize("suite", SUITES)
def test_suite(suite):
    tmp = tempfile.mkdtemp(prefix=f"khalen-{suite}-")
    # TMPDIR: every tempfile.mkdtemp() inside the suite lands in this folder too, so the whole run —
    # throw-away databases with made-up test data included — is removed afterwards (nothing left in /tmp)
    env = {**os.environ, "KHALEN_DB": os.path.join(tmp, "t.db"), "SOS_PHOTO_DIR": os.path.join(tmp, "sos_photos"),
           "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp,           # TEMP/TMP: the same on Windows
           "PYTHONIOENCODING": "utf-8", "PYTHONPATH": _paths.BACKEND}
    try:
        proc = subprocess.run([sys.executable, os.path.join(HERE, f"{suite}.py")], cwd=HERE, env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [line for line in proc.stdout.splitlines() if line.startswith("FAIL")]
    summary = (proc.stdout.strip().splitlines() or ["(no output)"])[-1]
    assert proc.returncode == 0, f"{suite}: {summary}\n" + "\n".join(failed[:20]) + ("\n" + proc.stderr[-2000:] if proc.stderr else "")


def test_photo_dir_follows_the_database():
    """Without SOS_PHOTO_DIR the photo folder is next to the DB in use — never the production one."""
    tmp = tempfile.mkdtemp()
    env = {k: v for k, v in os.environ.items() if k != "SOS_PHOTO_DIR"}
    env["KHALEN_DB"] = os.path.join(tmp, "x.db")
    env["PYTHONPATH"] = _paths.BACKEND
    try:
        out = subprocess.run([sys.executable, "-c", "import photos; print(photos.PHOTO_DIR)"], cwd=HERE, env=env,
                             capture_output=True, text=True, timeout=60).stdout.strip()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert out == os.path.join(tmp, "sos_photos"), out


def test_no_leftovers_in_tmp():
    """Test runs must not leave throw-away databases / photos in /tmp (each suite cleans its own folder)."""
    left = [n for n in os.listdir(tempfile.gettempdir()) if n.startswith("khalen-test_")]
    assert not left, left


def test_production_photos_untouched():
    """No production photo present before the tests may disappear or change. New files are fine:
    the site is live and users keep uploading while update.sh runs the tests."""
    if BEFORE is None:
        return
    now = dict(_snapshot(PROD_PHOTOS) or [])
    lost = [(n, size) for n, size in BEFORE if now.get(n) != size]
    assert not lost, f"tests removed or changed production photos: {lost}"


def test_local_node_scrubs_pii_before_the_home_node():
    """Zero-PII on the /local-ai route: question, history and case_state free text are scrubbed on the
    server before the request leaves for the home GPU node; case_state act / articles stay intact;
    a permanent tunnel host on khalen-k.com is accepted next to *.trycloudflare.com."""
    import asyncio

    import httpx

    import local_node

    iin, phone, fio = "900101300123", "+7 701 123 45 67", "Иванов Иван Иванович"
    body = local_node.LocalAskIn(
        question=f"Меня зовут {fio}, ИИН {iin}, телефон {phone}. Акимат не отвечает на обращение.",
        mode="chat",
        history=[{"role": "user", "text": f"Звонил с номера {phone}, ИИН {iin}"},
                 {"role": "assistant", "text": "Уточните дату обращения."}],
        case_state={"act": "APPK", "articles": ["76", "79-1"], "ready_for_draft": False,
                    "facts": [f"Заявитель {fio}", f"ИИН {iin}", "Ответ не получен"],
                    "missing_info": [f"Контакт {phone}"], "search_terms": ["срок ответа"]})
    clean = local_node._scrub_ask_payload(body)

    flat = json.dumps(clean, ensure_ascii=False)
    for secret in (iin, "701 123 45 67", "Иванов", "Иван Иванович"):
        assert secret not in flat, secret
    assert "[ИИН_СКРЫТО]" in clean["question"] and "[ТЕЛЕФОН_СКРЫТО]" in clean["question"]
    assert "[ФИО_СКРЫТО]" in clean["question"]
    assert "[ИИН_СКРЫТО]" in clean["history"][0]["text"] and "[ТЕЛЕФОН_СКРЫТО]" in clean["history"][0]["text"]
    assert clean["history"][1] == {"role": "assistant", "text": "Уточните дату обращения."}
    assert clean["case_state"]["act"] == "APPK" and clean["case_state"]["articles"] == ["76", "79-1"]
    assert "[ФИО_СКРЫТО]" in clean["case_state"]["facts"][0] and "[ИИН_СКРЫТО]" in clean["case_state"]["facts"][1]
    assert clean["case_state"]["facts"][2] == "Ответ не получен"
    assert "[ТЕЛЕФОН_СКРЫТО]" in clean["case_state"]["missing_info"][0]
    assert body.question.count(iin) == 1           # the validated model itself is not mutated

    # the endpoint really sends the scrubbed payload (node call mocked: nothing leaves the machine)
    sent = []

    async def fake_call(node, method, path, timeout, payload=None):
        sent.append(payload)
        return httpx.Response(200, json={"answer": "ok", "mode": "chat"})

    orig = local_node._read_node, local_node._node_call
    local_node._read_node = lambda: {"status": "online", "url": "https://gpu-node.khalen-k.com", "token": "t"}
    local_node._node_call = fake_call
    try:
        out = asyncio.run(local_node.local_node_ask(body))
    finally:
        local_node._read_node, local_node._node_call = orig
    assert out["answer"] == "ok" and sent and iin not in json.dumps(sent[0], ensure_ascii=False)

    tr = local_node.TUNNEL_RE
    assert tr.match("https://gpu-node.khalen-k.com") and tr.match("https://abc-def-1.trycloudflare.com")
    for bad in ("https://khalen-k.com", "http://gpu-node.khalen-k.com", "https://gpu-node.khalen-k.com.evil.io",
                "https://a.b.khalen-k.com", "https://gpu-node.khalen-k.com/path", "https://evil.com"):
        assert not tr.match(bad), bad


def test_gemini_retry_policy():
    """Gemini model chain: a transient 503 UNAVAILABLE or a network error gets ONE repeat of the same model after
    RETRY_PAUSE; 429 RESOURCE_EXHAUSTED and a timeout switch to the next model at once (no repeat); the defaults are
    TIMEOUT 55 s / BUDGET 120 s and the chain holds only the models checked live (no 3.8-flash / 4-hydrogen)."""
    import asyncio
    import time

    import httpx

    import gemini

    assert gemini.TIMEOUT == 55.0 and gemini.BUDGET == 120.0 and gemini.RETRY_PAUSE == 1.5
    assert "gemini-3.8-flash" not in gemini.MODELS and "gemini-4-hydrogen" not in gemini.MODELS
    ok = {"status": "out_of_scope", "area": "tax"}
    m0, m1, m2 = "model-a", "model-b", "model-c"
    calls, sleeps = [], []

    def run(plan):
        """plan: model -> list of outcomes in call order (int status, "ok", "timeout", "net")."""
        calls.clear(); sleeps.clear()
        queue = {m: list(v) for m, v in plan.items()}

        def handler(request):
            model = request.url.path.rsplit("/", 1)[1].split(":")[0]
            calls.append(model)
            what = queue[model].pop(0) if queue.get(model) else 503
            if what == "timeout":
                raise httpx.ReadTimeout("slow", request=request)
            if what == "net":
                raise httpx.ConnectError("proxy down", request=request)
            if what == "ok":
                return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(ok)}]}}]})
            name = {429: "RESOURCE_EXHAUSTED", 503: "UNAVAILABLE"}.get(what, "")
            return httpx.Response(what, json={"error": {"status": name}})

        async def fake_sleep(sec):
            sleeps.append(sec)

        saved = gemini.MODELS, gemini._transport, gemini.API_KEY, gemini.asyncio.sleep
        gemini.MODELS, gemini._transport, gemini.API_KEY = [m0, m1, m2], httpx.MockTransport(handler), "test-key"
        gemini.asyncio.sleep = fake_sleep
        try:
            return asyncio.run(gemini._generate("sys", "user", time.monotonic() + gemini.BUDGET))
        finally:
            gemini.MODELS, gemini._transport, gemini.API_KEY, gemini.asyncio.sleep = saved

    # 503 then 200 on the repeat: the SAME model answers after one 1.5 s pause
    assert run({m0: [503, "ok"]}) == (m0, ok) and calls == [m0, m0] and sleeps == [1.5]
    # 429 RESOURCE_EXHAUSTED: no repeat, no pause — straight to the next model
    assert run({m0: [429], m1: ["ok"]}) == (m1, ok) and calls == [m0, m1] and sleeps == []
    # a network error (not a timeout): one repeat, then the next model
    assert run({m0: ["net", "net"], m1: ["ok"]}) == (m1, ok) and calls == [m0, m0, m1] and sleeps == [1.5]
    # a timeout: no repeat (it would eat the budget)
    assert run({m0: ["timeout"], m1: ["ok"]}) == (m1, ok) and calls == [m0, m1] and sleeps == []
    # every model 503: two calls per model, then — Google overload, budget left — ONE more pass of the chain after
    # an 11 s pause, then None (-> 503 ai_unavailable); never a third pass
    assert gemini.CHAIN_PAUSE == 11.0 and gemini.CHAIN_RETRY_MIN_LEFT == 25.0
    assert run({}) is None and calls == [m0, m0, m1, m1, m2, m2] * 2 and sleeps == [1.5] * 3 + [11.0] + [1.5] * 3
    # the second pass answers: the overload wave passed during the pause
    assert run({m0: [503, 503, "ok"], m1: [503, 503], m2: [503, 503]}) == (m0, ok)
    assert calls == [m0, m0, m1, m1, m2, m2, m0] and sleeps == [1.5] * 3 + [11.0]
    # a network error counts as transient too
    assert run({m0: ["net", "net", "ok"], m1: ["net", "net"], m2: [503, 503]}) == (m0, ok) and 11.0 in sleeps
    # not only transient errors in the pass (a timeout / a 429) -> no second pass
    assert run({m0: ["timeout"], m1: [503, 503], m2: [503, 503]}) is None and 11.0 not in sleeps
    assert run({m0: [429], m1: [503, 503], m2: [503, 503]}) is None and 11.0 not in sleeps and len(calls) == 5

    # no repeat when the pause would not leave the 3 s minimum of the budget
    calls.clear(); sleeps.clear()
    saved = gemini.MODELS, gemini._transport, gemini.API_KEY
    gemini.MODELS, gemini.API_KEY = [m0], "test-key"
    gemini._transport = httpx.MockTransport(lambda r: (calls.append(1), httpx.Response(503, json={}))[1])
    try:
        assert asyncio.run(gemini._generate("sys", "user", time.monotonic() + 4.0)) is None and len(calls) == 1
        # less than 25 s of the budget left after an all-503 chain: no second pass, an honest None at once
        calls.clear()
        assert asyncio.run(gemini._generate("sys", "user", time.monotonic() + 20.0)) is None and len(calls) == 2
    finally:
        gemini.MODELS, gemini._transport, gemini.API_KEY = saved


def test_gemini_key_pool_rotation_and_cooldown():
    """GEMINI_API_KEYS pool: 429 RESOURCE_EXHAUSTED on key#1 -> key#1 rests 60 s and the SAME run goes on at once on
    key#2 from the first (fastest) model; while key#1 rests every new run goes straight to key#2; after 60 s key#1 is
    back in the round-robin; 503 never puts a key to rest; when every key rests there is no waiting — the chain goes
    on with the next model; the logs carry only key#1 / key#2, never a key or any part of it."""
    import asyncio
    import contextlib
    import io
    import time

    import httpx

    import gemini

    k1, k2 = "AIzaSyTEST-pool-key-one-1111111111", "AQ.TEST-pool-key-two-2222222222"
    assert gemini.parse_keys(f" {k1}, {k2};{k1} ;; \n") == [k1, k2]           # separators, blanks, duplicates
    assert gemini.KEY_COOLDOWN == 60.0
    ok = {"status": "out_of_scope", "area": "tax"}
    m0, m1 = "model-lite", "model-flash"
    plan: dict[str, list] = {}
    calls, sleeps = [], []
    now = [1000.0]

    def handler(request):
        key = request.headers["x-goog-api-key"]
        model = request.url.path.rsplit("/", 1)[1].split(":")[0]
        who = {k1: "key#1", k2: "key#2"}[key]
        calls.append((model, who))
        what = plan[who].pop(0) if plan.get(who) else "ok"
        if what == "ok":
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(ok)}]}}]})
        return httpx.Response(what, json={"error": {"status": {429: "RESOURCE_EXHAUSTED", 503: "UNAVAILABLE"}[what]}})

    async def fake_sleep(sec):
        sleeps.append(sec)

    saved = (gemini.KEYS, gemini.MODELS, gemini._transport, gemini.asyncio.sleep, gemini._clock,
             dict(gemini._cooldown_until), gemini._rr_idx)
    gemini.KEYS, gemini.MODELS, gemini._transport = [k1, k2], [m0, m1], httpx.MockTransport(handler)
    gemini.asyncio.sleep, gemini._clock = fake_sleep, (lambda: now[0])
    gemini._cooldown_until.clear()
    gemini._rr_idx = 0
    log = io.StringIO()

    def run():
        calls.clear(); sleeps.clear()
        with contextlib.redirect_stdout(log):
            return asyncio.run(gemini._generate("sys", "user", time.monotonic() + gemini.BUDGET))

    try:
        assert gemini.keys_count() == 2
        # 1. 429 on key#1 -> at once (no pause) the same run on key#2, from the first model, and it succeeds
        plan["key#1"] = [429]
        assert run() == (m0, ok) and calls == [(m0, "key#1"), (m0, "key#2")] and sleeps == []
        assert gemini._cooldown_until[0] == now[0] + 60.0
        # 2. during the 60 s every new run goes straight to key#2 (round-robin would otherwise alternate)
        for _ in range(3):
            now[0] += 15
            assert run() == (m0, ok) and calls == [(m0, "key#2")]
        # 3. after 60 s key#1 is back: the round-robin uses both keys again
        now[0] += 16                                                       # 1061 > 1060
        seen = {run() and calls[0][1] for _ in range(2)}
        assert seen == {"key#1", "key#2"}
        # 503 never puts a key to rest (Google's overload, not the key's quota): one repeat on the same key
        gemini._rr_idx = 0
        plan["key#1"] = [503]
        assert run() == (m0, ok) and calls == [(m0, "key#1"), (m0, "key#1")] and sleeps == [1.5]
        assert gemini._cooldown_until.get(0, 0) <= now[0]
        # every key rests: no waiting, the chain goes on with the next model on the current key
        gemini._rr_idx = 0
        plan["key#1"], plan["key#2"] = [429], [429]
        assert run() == (m1, ok) and calls == [(m0, "key#1"), (m0, "key#2"), (m1, "key#2")] and sleeps == []
        # 4. Zero-Log: ordinals only — no key, no prefix, no suffix
        text = log.getvalue()
        assert "key#1" in text and "key#2" in text and "resting 60 s -> key#2" in text
        for k in (k1, k2):
            assert k not in text and k[:8] not in text and k[-8:] not in text
    finally:
        (gemini.KEYS, gemini.MODELS, gemini._transport, gemini.asyncio.sleep, gemini._clock, cd, gemini._rr_idx) = saved
        gemini._cooldown_until.clear()
        gemini._cooldown_until.update(cd)


def test_gemini_prompt_whitespace_normalization_and_cap():
    """Token economy before the Gemini call: whitespace noise and page-break service lines are removed, never a word
    or a digit of the document; one document is capped at MAX_DOC_CHARS (AnalyzeIn already rejects longer ones)."""
    import re

    import gemini

    raw = ("Ответ №12 от 05.12.2026   \r\n\r\n\r\n\r\n--- Page 2 ---\n\fстатья 91 АППК\t \n— Страница 3 из 5 —\n"
           "Page 4 of 9\n=== Бет 6 ===\nВ стр. 5 указано: page 7 неверно\n\n\n\nИтог 1 000 тг.   ")
    out = gemini.normalize_ws(raw)
    assert out == ("Ответ №12 от 05.12.2026\n\nстатья 91 АППК\n\n"
                   "В стр. 5 указано: page 7 неверно\n\nИтог 1 000 тг."), repr(out)
    words = lambda s: re.findall(r"\w+", s)                                     # noqa: E731
    service = {"Page", "2", "Страница", "3", "из", "5", "4", "of", "9", "Бет", "6"}
    assert [w for w in words(raw) if w not in words(out)] == [] or set(words(raw)) - set(words(out)) <= service
    body = "Обычный текст обращения без служебных строк, 2026 год.\nВторая строка."
    assert gemini.normalize_ws(body) == body                                      # clean text is not touched
    prompt = gemini._user_prompt(raw, raw, {"scenario": "both"})
    assert "Page 2" not in prompt and "\n\n\n" not in prompt and "статья 91 АППК" in prompt

    assert gemini.MAX_DOC_CHARS == 60000
    src = open(os.path.join(os.path.dirname(gemini.__file__), "app.py"), encoding="utf-8").read()
    body = src[src.index("class AnalyzeIn"):src.index("def _clean")]
    assert body.count(f"max_length={gemini.MAX_DOC_CHARS})") == 2               # application + response -> 422 above
    big = gemini._user_prompt("а" * 70000, "б" * 70000, {"scenario": "both"})
    assert big.count("а") <= 60000 + 5 and "текст сокращён" in big and len(big) < 2 * 60000 + 500
