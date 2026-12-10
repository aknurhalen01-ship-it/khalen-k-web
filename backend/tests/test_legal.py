"""AI Response Analyzer (v2.6+, STRICTLY AI ONLY): paired analysis, Gemini model chain (mocked HTTP API), server-side
re-anonymisation, the personal archive (user_legal_docs) and «My SOS cases», «1 confirmed contact = 1 account»
(HTTP 409), and full deletion with the account. Real ASGI app, throw-away DB: python test_legal.py"""
import _paths  # noqa: F401,E402  (backend/ on sys.path, UTF-8 output)
import asyncio
import base64
import io
import json
import os
import re
import sqlite3
import tempfile
import time

TMP = tempfile.mkdtemp()
os.environ.update({"KHALEN_DB": os.path.join(TMP, "t.db"), "JWT_SECRET": "x" * 48, "ANALYTICS_SALT": "a" * 64,
                   "CONTACT_SALT": "c" * 64, "SOS_PHOTO_DIR": os.path.join(TMP, "sos_photos"),
                   "GEOIP_PATH": "/nonexistent.mmdb", "GEMINI_API_KEY": "", "TELEGRAM_BOT_TOKEN": "123456:TEST",
                   "TELEGRAM_BOT_USERNAME": "khalen_sos_test_bot", "TELEGRAM_WEBHOOK_SECRET": "hook-secret"})
import httpx  # noqa: E402
from PIL import Image  # noqa: E402

import app  # noqa: E402
import gemini  # noqa: E402
import mailer  # noqa: E402
from messages import MESSAGES  # noqa: E402

app._init_db()
app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
fails = []
MAILS, TG, GEM = [], [], []


def transport(request):
    body = json.loads(request.content or b"{}")
    if request.url.host == "api.resend.com":
        MAILS.append(body)
        return httpx.Response(200, json={"id": "m"})
    TG.append((request.url.path.rsplit("/", 1)[-1], body))
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})


mailer._transport = httpx.MockTransport(transport)
mailer.RESEND_API_KEY = "re_test"
GEM_PLAN = {}                   # model -> HTTP status or "timeout" (every call)
GEM_BAD = set()                 # models that answer 200 with an unusable (non-JSON) text
IN_RESULT = {
    "status": "in_scope", "area": "none", "subject": "Ремонт дороги и освещение во дворе",
    "demand_matrix": [{"demand": "Ремонт дороги", "response": "При наличии финансирования", "verdict": "formal"},
                      {"demand": "Сроки вывоза мусора", "response": "Нет ответа", "verdict": "ignored"}],
    "checks": [{"check": "deadlines", "status": "violation", "finding": "Сроки не названы (ст. 76 АППК РК)."},
               {"check": "competence", "status": "ok", "finding": "Ответ дан акиматом района."}],
    "classification": {"category": "Благоустройство", "branch": "Административное право", "adilet_section": "АППК РК"},
    "analysis": "Госорган не ответил по существу на требование №2 (ст. 79 АППК РК).",
    "articles": [{"act_name": "Административный процедурно-процессуальный кодекс Республики Казахстан", "article": "ст. 79",
                  "violation_reason": "Нет мотивированного ответа по существу.", "adilet_url": "https://adilet.zan.kz/rus/docs/K2000000350"}],
    # the model echoes a name and a phone: the server's Zero-PII pass must remove them again
    "draft_document": "Жалоба в вышестоящий орган. Заявитель Иванов Иван Иванович, тел. +7 701 999 88 77.\n"
                      "Прошу обязать акимат дать ответ по существу.\nДата: ______________    Подпись: ______________",
}


def gemini_api(request):
    model = request.url.path.split("/models/")[1].split(":")[0]
    body = json.loads(request.content)
    GEM.append({"model": model, "url": str(request.url), "key": request.headers.get("x-goog-api-key"), "body": body})
    plan = GEM_PLAN.get(model, 200)
    if plan == "timeout":
        raise httpx.ReadTimeout("simulated timeout", request=request)
    if plan != 200:
        return httpx.Response(plan, json={"error": {"code": plan, "status": "UNAVAILABLE", "message": "high demand"}})
    if model in GEM_BAD:
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "STATUS: IN_SCOPE (not JSON)"}]}}]})
    # a stand-in for the model's SEMANTIC decision (the real one is checked live after the deploy)
    user_text = json.dumps(body["contents"], ensure_ascii=False)
    if "мошеннику" in user_text:
        obj = {"status": "out_of_scope", "area": "criminal"}
    elif "выгнал" in user_text:
        obj = {"status": "out_of_scope", "area": "labour"}
    else:
        obj = IN_RESULT
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(obj, ensure_ascii=False)}]}}]})


gemini._transport = httpx.MockTransport(gemini_api)


def check(name, ok, extra=""):
    print(("OK  " if ok else "FAIL"), name, "" if ok else extra)
    if not ok:
        fails.append(name)


async def _call(method, path, body=None, cookie=None, headers=()):
    raw = json.dumps(body).encode() if body is not None else b""
    p, _, q = path.partition("?")
    hdrs = [(b"host", b"test"), (b"content-type", b"application/json")] + [(k.encode(), v.encode()) for k, v in headers]
    if cookie:
        hdrs.append((b"cookie", f"khalen_token={cookie}".encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": p, "raw_path": p.encode(), "query_string": q.encode(), "root_path": "", "headers": hdrs,
             "client": ("127.0.0.1", 1), "server": ("test", 80)}
    out = {"body": b""}
    done = False

    async def receive():
        nonlocal done
        if done:
            await asyncio.sleep(3600)
        done = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    await app.app(scope, receive, send)
    return out["status"], out["body"]


def call(method, path, body=None, cookie=None, headers=()):
    s, raw = asyncio.run(_call(method, path, body, cookie, headers))
    try:
        return s, json.loads(raw) if raw else None
    except ValueError:
        return s, raw


def user(name):
    with app.db() as c:                   # sign-up flow itself: test_register.py
        app.create_account(c, name, app.bcrypt.hashpw(b"Str0ng-pass", app.bcrypt.gensalt(4)).decode())
    with app.db() as c:
        uid = c.execute("SELECT id FROM users WHERE username_lc = ?", (name,)).fetchone()["id"]
    return uid, app._issue_token(app.Response(), uid)


def ru(key, **kw):
    return MESSAGES[key]["ru"].format(**kw)


def code_of_last_mail():
    return re.search(r"Khalen K: (\d{6})", MAILS[-1]["text"]).group(1)


def verify_email(tok, email):
    s, d = call("POST", "/api/me/verify/email", {"email": email}, tok)
    if s != 200:
        return s, d
    return call("POST", "/api/me/verify/email/confirm", {"code": code_of_last_mail()}, tok)


HOOK = [("x-telegram-bot-api-secret-token", "hook-secret")]


def tg_start(chat, text):
    TG.clear()
    call("POST", "/api/telegram/webhook", {"update_id": 1, "message": {"message_id": 1, "date": 0, "text": text,
                                                                       "chat": {"id": chat, "type": "private"}, "from": {"id": chat}}}, headers=HOOK)
    return next((p.get("text", "") for m, p in reversed(TG) if m == "sendMessage"), "")


# ---------------------------------------------------------------- 1. one confirmed contact = one account
check("normalisation before HMAC: «  Test@Mail.KZ » == «test@mail.kz»",
      app.contact_hash("email", "  Test@Mail.KZ ") == app.contact_hash("email", "test@mail.kz"))
check("normalisation before HMAC: Telegram chat id 777 == « 777 »", app.contact_hash("telegram", 777) == app.contact_hash("telegram", " 777 "))
uA, tA = user("legal_a")
uB, tB = user("legal_b")
s, d = verify_email(tA, "Test@Mail.kz")
check("account A confirms Test@Mail.kz", s == 200 and d["contact_verified"], (s, d))
MAILS.clear()
s, d = call("POST", "/api/me/verify/email", {"email": "test@mail.kz"}, tB)
check("account B: the same e-mail in another case -> 409 «already linked»", s == 409 and d["detail"] == ru("contact_taken_email"), (s, d))
check("…and no code e-mail is sent at all", not MAILS, MAILS)
s, d = call("POST", "/api/me/verify/email", {"email": "  TEST@MAIL.KZ "}, tB)
check("…upper case + spaces -> 409 as well", s == 409, (s, d))
# race: B requested a code while the address was free; A takes it before B confirms
s, _ = call("POST", "/api/me/verify/email", {"email": "race@mail.kz"}, tB)
code_b = code_of_last_mail()
s, d = verify_email(tA, "Race@Mail.kz")
s, d = call("POST", "/api/me/verify/email/confirm", {"code": code_b}, tB)
check("race: B confirms a code for an address A linked meanwhile -> 409", s == 409 and d["detail"] == ru("contact_taken_email"), (s, d))
with app.db() as c:
    hA = c.execute("SELECT verified_hash FROM users WHERE id = ?", (uA,)).fetchone()[0]
    try:
        c.execute("UPDATE users SET verified_hash = ? WHERE id = ?", (hA, uB))
        unique = False
    except sqlite3.IntegrityError:
        unique = True
check("SQLite UNIQUE index on users.verified_hash rejects a duplicate", unique)
with app.db() as c:
    idx = c.execute("SELECT sql FROM sqlite_master WHERE name = 'idx_users_verified_hash'").fetchone()[0]
check("…partial index: only non-empty hashes", "UNIQUE" in idx and "IS NOT NULL" in idx, idx)

# production data from before the rule: the same contact confirmed on two accounts -> the start-up
# migration must not crash (it did once in production): the oldest account keeps it, the other is reset
uX, tX = user("legal_old1")
uY, tY = user("legal_old2")
dupe = app.contact_hash("email", "shared@mail.kz")
with app.db() as c:
    c.execute("DROP INDEX idx_users_verified_hash")
    c.execute("UPDATE users SET contact_verified = 1, verified_channel = 'email', verified_hash = ? WHERE id IN (?, ?)", (dupe, uX, uY))
try:
    app._init_db()
    app.set_sos_disabled(False); app.set_victories_submit_disabled(False)  # this suite covers the working modules (the «under revision» switches: pytest_suite.py)
    started = True
except sqlite3.IntegrityError as e:
    started = str(e)
with app.db() as c:
    kept = [tuple(r) for r in c.execute("SELECT id, contact_verified, verified_hash IS NOT NULL FROM users WHERE id IN (?, ?) ORDER BY id", (uX, uY))]
    idx_ok = c.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'idx_users_verified_hash'").fetchone()[0] == 1
check("start-up migration with duplicate contacts does not crash and creates the UNIQUE index", started is True and idx_ok, started)
check("…the oldest account keeps the contact, the newer one is reset (may confirm another contact)",
      kept == [(uX, 1, 1), (uY, 0, 0)], kept)

# Telegram: chat 777 bound to C, then D tries the same chat
uC, tC = user("legal_c")
uD, tD = user("legal_d")
link = call("POST", "/api/me/verify/telegram", None, tC)[1]["url"]
check("C links Telegram chat 777", "успешно подтверждён" in tg_start(777, "/start " + link.split("start=")[1]))
link = call("POST", "/api/me/verify/telegram", None, tD)[1]["url"]
reply = tg_start(777, "/start " + link.split("start=")[1])
check("D with the same Telegram chat -> refused «already linked to another account»",
      "уже привязан к другому аккаунту" in reply and call("GET", "/api/me", None, tD)[1]["contact_verified"] is False, reply)
s, d = call("GET", "/api/me/verify/telegram/status", None, tD)
check("…the site sees it too: the same chat_id for a second account -> HTTP 409", s == 409 and d["detail"] == ru("contact_taken_telegram"), (s, d))
s, d = call("GET", "/api/me/verify/telegram/status", None, tD)
check("…reported once, then the poll is back to «pending»", s == 200 and d["status"] == "pending", (s, d))
s, d = call("GET", "/api/me/verify/telegram/status", None, tC)
check("…and for C the status is «verified»", s == 200 and d["status"] == "verified" and d["profile"]["verified_channel"] == "telegram", (s, d))
link = call("POST", "/api/me/verify/telegram", None, tD)[1]["url"]
reply = tg_start(" 777 ", "/start " + link.split("start=")[1])
check("…chat_id with spaces is normalised (str().strip()) and refused as well",
      "уже привязан к другому аккаунту" in reply and call("GET", "/api/me/verify/telegram/status", None, tD)[0] == 409, reply)
s, d = verify_email(tD, "d@mail.kz")
check("D can still confirm its own e-mail", s == 200 and d["contact_verified"], (s, d))

# ---------------------------------------------------------------- 2. access + «STRICTLY AI ONLY» (no GEMINI_API_KEY)
# Since v2.6 there is no demo / template / keyword substitute: without an AI answer the request ends with an
# honest HTTP 503 «ai_unavailable» — nothing stored, nothing charged.
APP = ("Прошу провести ремонт дороги по улице Абая и установить освещение во дворе. "
       "Прошу также разъяснить сроки вывоза мусора. Заявитель: Иванов Иван Иванович, ИИН 900101300123, "
       "тел. +7 701 123 45 67, e-mail ivanov@mail.kz.")
RESP = ("Ваше обращение рассмотрено. Сообщаем, что ремонт дороги будет проведён при наличии финансирования. "
        "Разъясняем, что вопрос рассмотрен в пределах компетенции. Исполнитель Петрова Анна Сергеевна, тел. 8 727 300 40 50.")
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP}, None)
check("analysis as guest -> 401", s == 401, s)
uE, tE = user("legal_e")
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP}, tE)
check("analysis without a confirmed contact -> 403 verification_required", s == 403 and d.get("code") == "verification_required", (s, d))
verify_email(tE, "e@mail.kz")
s, d = call("POST", "/api/lawyer/analyze", {"application": "коротко", "response": "тоже коротко"}, tE)
check("both texts shorter than 30 characters -> 400", s == 400 and d["detail"] == ru("law_need_text"), (s, d))


def docs_of(uid):
    with app.db() as c:
        return c.execute("SELECT COUNT(*) FROM user_legal_docs WHERE user_id = ?", (uid,)).fetchone()[0]


def used_of(uid):
    with app.db() as c:
        return c.execute("SELECT daily_requests_used FROM users WHERE id = ?", (uid,)).fetchone()[0]


GEM.clear()
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP, "authority": "Акимат района",
                                            "target_type": "complaint"}, tE)
check("no GEMINI_API_KEY -> 503 ai_unavailable, no call to Google, no substitute text",
      s == 503 and d.get("code") == "ai_unavailable" and d.get("message") == ru("ai_unavailable") and not GEM, (s, d))
check("…nothing stored in the archive and the daily limit is not charged", docs_of(uE) == 0 and used_of(uE) == 0)
check("…/api/lawyer/config says ai = false", call("GET", "/api/lawyer/config")[1]["ai"] is False)

# ---------------------------------------------------------------- 3. Gemini (mocked HTTP API): model chain, Zero-PII
gemini.API_KEY = "test-gemini-key"
GEM.clear()
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP, "authority": "Акимат района",
                                            "target_type": "complaint"}, tE)
check("AI answer: 200, status in_scope, mode ai, the first model of the chain, ONE call",
      s == 200 and d.get("status") == "in_scope" and d.get("mode") == "ai" and d.get("model") == gemini.MODELS[0]
      and len(GEM) == 1, (s, d if s != 200 else d.get("model"), len(GEM)))
check("…charged once (daily_requests_used = 1)", d.get("daily_requests_used") == 1 and used_of(uE) == 1, d.get("daily_requests_used"))
sent = json.dumps(GEM[-1]["body"], ensure_ascii=False)
check("only anonymised texts are sent to Gemini (application AND response)",
      not any(x in sent for x in ("900101300123", "701 123 45 67", "ivanov@mail.kz", "Иванов Иван", "Петрова Анна"))
      and "ремонт дороги" in sent and "при наличии финансирования" in sent, sent[:400])
check("API key only in the x-goog-api-key header, never in the URL",
      GEM[-1]["key"] == "test-gemini-key" and "test-gemini-key" not in GEM[-1]["url"], GEM[-1]["url"])
gc = GEM[-1]["body"].get("generationConfig", {})
check("deterministic Structured Output: temperature 0.0, topP 0.1, topK 1, JSON with the result schema",
      gc.get("temperature") == 0.0 and gc.get("topP") == 0.1 and gc.get("topK") == 1
      and gc.get("responseMimeType") == "application/json" and gc.get("responseSchema") == gemini.RESULT_SCHEMA, gc)
with app.db() as c:
    row = dict(c.execute("SELECT * FROM user_legal_docs WHERE id = ?", (d["doc_id"],)).fetchone())
blob = json.dumps(row, ensure_ascii=False)
check("saved to user_legal_docs", row["user_id"] == uE and row["authority"] == "Акимат района" and row["target_type"] == "complaint", row)
check("server re-anonymised EVERYTHING stored (the texts AND what the model echoed back)",
      not any(x in blob for x in ("900101300123", "701 123 45 67", "ivanov@mail.kz", "Иванов Иван", "Петрова Анна",
                                  "727 300 40 50", "701 999 88 77")), blob[:600])
check("…placeholders instead", all(x in blob for x in ("[ИИН_СКРЫТО]", "[ТЕЛЕФОН_СКРЫТО]", "[EMAIL_СКРЫТО]", "[ФИО_СКРЫТО]")), blob[:600])
check("…stored output == the output returned to the user, with the adilet.zan.kz APPC link",
      row["generated_output"] == d["output"] and gemini.ADILET_RU in d["output"], d["output"][-300:])
check("…the AI marking (Art. 21, Law No. 230-VIII) is the first line of the draft",
      d["ai"]["draft_document"].splitlines()[0].strip() == gemini.SERVICE_LINE["ru"].strip(), d["ai"]["draft_document"][:200])
check("response returns the sanitized texts for the UI", "[ИИН_СКРЫТО]" in d["sanitized_application"], d["sanitized_application"][:200])
cfg = call("GET", "/api/lawyer/config")[1]
check("/api/lawyer/config: ai = true with the model list", cfg["ai"] is True and cfg["models"] == gemini.MODELS, cfg)
check("/api/lawyer/config: keys_count = the pool size, never a key or any part of it",
      cfg.get("keys_count") == 1 and gemini.API_KEY not in json.dumps(cfg) and gemini.API_KEY[:6] not in json.dumps(cfg), cfg)

# one analysis per user at a time: while the first run of this user is going (or waits in the queue) a second one
# gets 409 «analysis_running» on both endpoints — nothing charged, nothing stored, no AI call
used, n_docs, n_gem = used_of(uE), docs_of(uE), len(GEM)
app._ACTIVE_RUNS[uE] = time.monotonic()
for path in ("/api/lawyer/analyze", "/api/lawyer/analyze-stream"):
    s409, d409 = call("POST", path, {"application": APP, "response": RESP}, tE)
    check(f"{path}: a second parallel run of the same user -> 409 analysis_running",
          s409 == 409 and d409.get("code") == "analysis_running" and "обрабатывается" in d409.get("detail", ""),
          (s409, d409))
check("…the refused run called no AI, charged nothing and stored nothing",
      used_of(uE) == used and docs_of(uE) == n_docs and len(GEM) == n_gem, (used_of(uE), docs_of(uE), len(GEM)))
app._ACTIVE_RUNS[uE] = time.monotonic() - app._RUN_STALE - 1          # a stale claim (a stream that never started)
s200, _ = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP}, tE)
check("…a stale claim does not block the user; after a run the claim is released",
      s200 == 200 and uE not in app._ACTIVE_RUNS, (s200, app._ACTIVE_RUNS))

# the model chain: 503 -> ONE repeat of the same model, then the next; 429 / timeout / invalid answer -> the next at once
gemini.RETRY_PAUSE = 0.01                 # the real pause (1.5 s) is not needed to check the order of the calls
gemini.CHAIN_PAUSE = 0.01                 # nor the 11 s pause before an extra pass of the chain
GEM.clear(); GEM_PLAN[gemini.MODELS[0]] = 503
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP}, tE)
check("first model 503 twice -> one repeat, then the second model answers",
      s == 200 and d.get("model") == gemini.MODELS[1]
      and [g["model"] for g in GEM] == [gemini.MODELS[0], gemini.MODELS[0], gemini.MODELS[1]], (s, [g["model"] for g in GEM]))
GEM.clear(); GEM_PLAN.clear(); GEM_BAD.add(gemini.MODELS[0])
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP}, tE)
check("first model returns unusable JSON -> the next model", s == 200 and d.get("model") == gemini.MODELS[1], (s, d.get("model")))
GEM_BAD.clear()
used, n_docs = used_of(uE), docs_of(uE)
GEM.clear(); GEM_PLAN.update({m: 503 for m in gemini.MODELS})
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP}, tE)
check("every model 503 -> 3 more passes after a pause, then 503 ai_unavailable (2 calls per model per pass)",
      s == 503 and d.get("code") == "ai_unavailable" and len(GEM) == 8 * len(gemini.MODELS), (s, len(GEM)))
check("…nothing stored, nothing charged", used_of(uE) == used and docs_of(uE) == n_docs, (used_of(uE), docs_of(uE)))
GEM.clear(); GEM_PLAN.clear(); GEM_PLAN.update({gemini.MODELS[0]: 429, gemini.MODELS[1]: "timeout"})
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP}, tE)
check("429 quota and a timeout switch models at once (no repeat): the last model answers",
      s == 200 and d.get("model") == gemini.MODELS[-1] and len(GEM) == len(gemini.MODELS), (s, d.get("model"), len(GEM)))
GEM_PLAN.clear()
with app.db() as c:                       # the chain tests above are not part of the cabinet below
    c.execute("DELETE FROM user_legal_docs WHERE user_id = ? AND id > (SELECT MIN(id) FROM user_legal_docs WHERE user_id = ?)", (uE, uE))

# semantic scope: decided by the MODEL (status out_of_scope + area), nothing saved
FRAUD = ("Я перевела деньги мошеннику, который представился сотрудником банка, полиция ничего не делает. "
         "Помогите вернуть деньги, я в отчаянии, это все мои сбережения.")
used, n_docs = used_of(uE), docs_of(uE)
GEM.clear()
s, d = call("POST", "/api/lawyer/analyze", {"application": FRAUD, "response": RESP}, tE)
check("emotional fraud story (no articles) -> out_of_scope, area criminal, decided by the model (1 call), nothing saved",
      s == 200 and d.get("status") == "out_of_scope" and d.get("category") == "criminal" and d.get("doc_id") is None
      and len(GEM) == 1 and docs_of(uE) == n_docs, (s, d))
check("…the refusal names the area in plain words, then what Khalen K does",
      d.get("notice", "").startswith(ru("scope_area_criminal")) and ru("law_out_of_scope") in d.get("notice", ""), d.get("notice"))
check("…the model did answer, so the run is charged", used_of(uE) == used + 1)
s, d = call("POST", "/api/lawyer/analyze", {"application": "Начальник выгнал меня с работы без приказа и не платит зарплату уже "
                                                           "три месяца, что делать?", "response": RESP}, tE, headers=[("x-lang", "kk")])
check("emotional dismissal story -> out_of_scope, area labour, notice in the user's language (kk)",
      d.get("status") == "out_of_scope" and d.get("category") == "labour"
      and d.get("notice", "").startswith(MESSAGES["scope_area_labour"]["kk"]), d)

# the user's manual clean-up in the preview (tap-to-hide / hide everywhere) arrives as [СКРЫТО] and stays
TAPPED = RESP.replace("финансирования", "[СКРЫТО]") + " Земельный участок ТОО [СКРЫТО] по улице [СКРЫТО]."
s, d = call("POST", "/api/lawyer/analyze", {"application": "Прошу [СКРЫТО] провести ремонт дороги во дворе дома.",
                                            "response": TAPPED}, tE)
with app.db() as c:
    row2 = dict(c.execute("SELECT * FROM user_legal_docs WHERE id = ?", (d["doc_id"],)).fetchone())
check("manual [СКРЫТО] masks from the tap-censor survive the server's re-anonymisation and are stored as sent",
      s == 200 and row2["sanitized_response"].count("[СКРЫТО]") == 3 and "Прошу [СКРЫТО] провести" in row2["sanitized_application"], row2)

# the daily limit: 429 «ai_limit» BEFORE any AI call — nothing charged, nothing stored
app.AI_PER_DAY = used_of(uE)
GEM.clear()
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP}, tE)
check("daily AI limit reached -> 429 ai_limit, no Gemini call", s == 429 and d.get("code") == "ai_limit" and not GEM, (s, d))
app.AI_PER_DAY = 20
s, d = call("POST", "/api/lawyer/analyze-stream", {"application": APP, "response": RESP, "authority": "Акимат района"}, tE)
check("the streaming route (SSE) ends with a «result» event and saves the record",
      s == 200 and isinstance(d, bytes) and b"event: result" in d and docs_of(uE) == 3, (s, d[:300] if isinstance(d, bytes) else d))
s, d = call("POST", "/api/lawyer/analyze", {"application": APP, "response": RESP, "authority": "Акимат района"}, tE)

# ---------------------------------------------------------------- 4. the personal cabinet
s, docs = call("GET", "/api/me/docs", None, tE)
check("«My applications / My responses»: GET /api/me/docs lists the records, newest first",
      s == 200 and len(docs) == 4 and docs[0]["created_at"] >= docs[-1]["created_at"], (s, len(docs or [])))
check("…each record has the anonymised application, response and analysis",
      all(x["application"] and x["response"] and x["output"] for x in docs) and "[ИИН_СКРЫТО]" in docs[0]["application"], docs[0])
s, other = call("GET", "/api/me/docs", None, tA)
check("another account sees none of them", s == 200 and other == [], other)
s, d = call("DELETE", f"/api/me/docs/{docs[0]['id']}", None, tA)
check("deleting someone else's record -> 404", s == 404 and d["detail"] == ru("doc_not_found"), (s, d))
s, d = call("DELETE", f"/api/me/docs/{docs[0]['id']}", None, tE)
check("deleting my own record -> 200 and it is gone", s == 200 and len(call("GET", "/api/me/docs", None, tE)[1]) == 3, (s, d))
for i in range(app.LEGAL_DOCS_KEEP + 5):
    app.save_legal_doc(uE, f"Дело {i}", "", "complaint", "", RESP, "")
with app.db() as c:
    n = c.execute("SELECT COUNT(*) FROM user_legal_docs WHERE user_id = ?", (uE,)).fetchone()[0]
    newest = c.execute("SELECT title FROM user_legal_docs WHERE user_id = ? ORDER BY id DESC LIMIT 1", (uE,)).fetchone()[0]
check(f"archive keeps only the {app.LEGAL_DOCS_KEEP} newest records per account", n == app.LEGAL_DOCS_KEEP and newest == f"Дело {app.LEGAL_DOCS_KEEP + 4}", n)

# «My SOS cases»: alerts I posted + alerts I closed as a registry volunteer
b = io.BytesIO(); Image.new("RGB", (40, 30), (1, 2, 3)).save(b, "JPEG")
photo = "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()
ALERT = {"region": "ala", "category": "lost", "landmark": "Парк Горького", "description": "Рыжий кот с ошейником",
         "contact_info": "@cat_owner", "consent": True}
s, mine = call("POST", "/api/sos", ALERT, tE)
s, other_alert = call("POST", "/api/sos", ALERT, tA)
with app.db() as c:                                  # E becomes a registry volunteer with its confirmed e-mail
    c.execute("INSERT INTO sos_volunteers (region, channel, destination, source, is_verified, unsubscribe_token, created_at) "
              "VALUES ('ala', 'email', 'e@mail.kz', 'self', 1, 'u-e', ?)", (app._now_iso(),))
s, d = call("POST", f"/api/sos/{other_alert['id']}/report", {"text": "Кота вернули хозяину, всё хорошо", "photos": [photo]}, tE)
check("E closes A's alert as a volunteer", s == 200, (s, d))
s, cases = call("GET", "/api/me/sos", None, tE)
check("«My SOS cases»: my alerts (active) and the alerts I closed (with the report)",
      s == 200 and [a["id"] for a in cases["created"]] == [mine["id"]] and cases["created"][0]["status"] == "active"
      and [a["id"] for a in cases["closed"]] == [other_alert["id"]] and cases["closed"][0]["report"], cases)
s, casesA = call("GET", "/api/me/sos", None, tA)
check("…A sees its own (now closed) alert among its alerts", [a["status"] for a in casesA["created"]] == ["resolved"] and casesA["closed"] == [], casesA)

# ---------------------------------------------------------------- 5. account deletion: history + contact gone
s, d = call("DELETE", "/api/account", None, tE)
check("DELETE /api/account -> 200 with the number of archive records deleted", s == 200 and d["legal_docs_deleted"] == app.LEGAL_DOCS_KEEP, (s, d))
with app.db() as c:
    left = c.execute("SELECT COUNT(*) FROM user_legal_docs WHERE user_id = ?", (uE,)).fetchone()[0]
    urow = c.execute("SELECT COUNT(*) FROM users WHERE id = ?", (uE,)).fetchone()[0]
check("user_legal_docs of the deleted account: 0 rows; users row gone", left == 0 and urow == 0, (left, urow))
s, d = call("DELETE", "/api/account", None, tA)
uF, tF = user("legal_f")
s, d = verify_email(tF, "TEST@mail.kz")
check("after A deleted its account, its e-mail is free again for another account", s == 200 and d["contact_verified"], (s, d))

# ---------------------------------------------------------------- 6. interface
web = _paths.WEB
js = open(os.path.join(web, "app.js"), encoding="utf-8").read()
html = open(os.path.join(web, "index.html"), encoding="utf-8").read()
check("interface: two inputs (application + response) with PDF upload each",
      all(x in html for x in ('id="app-text"', 'id="pdf-app"', 'id="law-text"', 'id="pdf"')), "")
check("interface: separate cleaned previews and the paired streaming call (POST /api/lawyer/analyze-stream)",
      "preview.app" in js and "preview.resp" in js and "fetch('/api/lawyer/analyze-stream'" in js)
check("interface: cabinet tabs «My applications / responses & analyses / SOS cases»",
      all(x in html for x in ('data-cab="apps"', 'data-cab="answers"', 'data-cab="sos"')) and "api('me/docs')" in js and "api('me/sos')" in js)
check("interface: tap-to-hide, «hide selection», «hide a phrase everywhere», reset",
      all(x in html for x in ('id="mask-tap"', 'id="mask-sel"', 'id="mask-phrase"', 'id="mask-reset"')) and "class: 'preview-edit'" in js)
check("interface: only the final preview text is sent (one last local pass, then re-check)",
      "currentText(w)" in js and "app: final.app" in js and "const text = final.resp" in js and "law.recheck" in js)
css = open(os.path.join(web, "app.css"), encoding="utf-8").read()
check("interface: out_of_scope card + adilet.zan.kz links in «Legal basis»",
      "gate.data.status === 'out_of_scope'" in js and "function renderOutOfScope" in js
      and "function adiletLink" in js and "https://adilet.zan.kz/rus/docs/K2000000350" in js)
check("«Legal basis»: article cards (.art-list / .art-card) and a classification grid that becomes one column under 600px",
      ".art-list { list-style:none; display:grid;" in css and ".art-card { display:grid;" in css
      and ".ai-class { display:grid; grid-template-columns:minmax(140px, 200px) 1fr;" in css
      and "@media (max-width: 599px) { .ai-class { grid-template-columns:1fr;" in css)
consent_tag = re.search(r'<input[^>]*id="law-consent"[^>]*>', html).group(0)
check("responsibility checkbox: empty by default, no autofill", "checked" not in consent_tag and 'autocomplete="off"' in consent_tag, consent_tag)
i18n = open(os.path.join(web, "i18n.js"), encoding="utf-8").read()
check("checkbox text in kk / ru / en cites Law No. 94-V",
      i18n.count("№ 94-V") >= 2 and "No. 94-V" in i18n and "Я лично проверил(а) оба текста" in i18n)
check("Terms §4 (3 languages): AI Response Analyzer rules — no uncleaned personal data, user checks the preview",
      "4. Правила публикаций и использования ИИ-анализатора отписок" in html and "4. Rules for posting and for using the AI Response Analyzer" in html
      and "4. Жарияланымдар және Жауаптарды ЖИ-талдағышты пайдалану қағидалары" in html and html.count("№ 94-V «О персональных данных") >= 1)

print(f"\n{'FAILED: ' + ', '.join(fails) if fails else 'all AI Response Analyzer / archive / contact checks passed'}")
raise SystemExit(1 if fails else 0)
