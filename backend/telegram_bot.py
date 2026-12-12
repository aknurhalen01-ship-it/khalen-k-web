"""Telegram bot for «SOS: Құйрықтылар / Хвостатые / Paws» (ҚАЗ · РУС · ENG).

Updates arrive through a webhook (POST /api/telegram/webhook, protected by the
X-Telegram-Bot-Api-Secret-Token header) — no polling, so the uvicorn workers never compete.
This module holds the texts, keyboards and Bot API calls; the database work is passed in by
app.py as a small `store` object (subscribe / unsubscribe / status).

Zero-Log: nothing here prints chat ids, names, usernames or message texts — only the API
method and the HTTP status."""
import html
import re

import httpx

import mailer
from regions import REGIONS

API = "https://api.telegram.org"
LANGS = ("kk", "ru", "en")
_e = html.escape


# ---------------------------------------------------------------- texts
GREETING = (
    "🐾 <b>Khalen K · SOS</b>\n\n"
    "🇰🇿 Сәлеметсіз бе! Бұл «SOS: Құйрықтылар» боты: ол сіздің аймағыңыздағы көмекке мұқтаж жануарлар "
    "туралы сигналдарды жібереді.\n\n"
    "🇷🇺 Здравствуйте! Это бот «SOS: Хвостатые»: он присылает сигналы о животных, которым нужна помощь "
    "в вашем регионе.\n\n"
    "🇬🇧 Hello! This is the “SOS: Paws” bot: it sends alerts about animals in need in your region.\n\n"
    "Тілді таңдаңыз · Выберите язык · Choose a language:"
)
VERIFIED = (
    "✅ <b>Khalen K</b>\n\n"
    "🇰🇿 Khalen K аккаунты сәтті расталды!\n"
    "🇷🇺 Аккаунт Khalen K успешно подтверждён!\n"
    "🇬🇧 Your Khalen K account has been confirmed!\n\n"
    "🔒 Аккаунтта тек чат нөмірінің қайтымсыз хеші сақталады · В аккаунте хранится только необратимый хеш "
    "номера чата · Only an irreversible hash of the chat number is stored with the account.\n\n"
    "🐾 Сигналдарды фото-есеппен жабу үшін осы чатты аймаққа жазыңыз · Чтобы закрывать сигналы фото-отчётом, "
    "подпишите этот чат на регион · To close alerts with photo reports, subscribe this chat to a region: /start"
)
VERIFY_BAD = (
    "⚠️ Сілтеме ескірген немесе қолданылған — профильден жаңасын алыңыз.\n"
    "⚠️ Ссылка устарела или уже использована — получите новую в профиле.\n"
    "⚠️ The link has expired or was already used — get a new one in your profile."
)
VERIFY_TAKEN = (
    "⛔ Бұл Telegram басқа аккаунтқа байланыстырылған.\n"
    "⛔ Этот Telegram уже привязан к другому аккаунту.\n"
    "⛔ This Telegram is already linked to another account.\n\n"
    "Бір байланыс — бір аккаунт · Один контакт — один аккаунт · One contact — one account"
)
REG_CONFIRMED = (
    "✅ <b>Khalen K</b>\n\n"
    "🇰🇿 Telegram расталды! Сайтқа оралыңыз — тіркелу автоматты түрде аяқталады.\n"
    "🇷🇺 Telegram подтверждён! Вернитесь на сайт — регистрация завершится автоматически.\n"
    "🇬🇧 Telegram confirmed! Go back to the website — your sign-up will finish automatically.\n\n"
    "🔒 Аккаунтта тек чат нөмірінің қайтымсыз хеші сақталады · В аккаунте хранится только необратимый хеш "
    "номера чата · Only an irreversible hash of the chat number is stored with the account."
)
REG_BAD = (
    "⚠️ Тіркелу сілтемесі ескірген немесе қолданылған — сайтта тіркелуді қайта бастаңыз.\n"
    "⚠️ Ссылка регистрации устарела или уже использована — начните регистрацию на сайте заново.\n"
    "⚠️ The sign-up link has expired or was already used — start the sign-up on the website again."
)
# Password recovery v2 (t.me/<bot>?start=reset or /reset): a one-time link to this chat, in the user's language
RESET_LINK = {
    "kk": "🔑 <b>Khalen K</b>\n\nҚұпиясөзді ауыстыру сілтемесі (15 минут жарамды, бір рет қолданылады):\n{url}\n\n"
          "Сілтеме құпиясөз енгізу терезесін бірден ашады.\nЕгер сіз қалпына келтіруді сұрамаған болсаңыз, бұл "
          "хабарды елемеңіз — құпиясөз өзгермейді.",
    "ru": "🔑 <b>Khalen K</b>\n\nСсылка для смены пароля (действует 15 минут, одноразовая):\n{url}\n\n"
          "Ссылка сразу откроет окно ввода нового пароля.\nЕсли вы не запрашивали восстановление, просто "
          "проигнорируйте это сообщение — пароль не изменится.",
    "en": "🔑 <b>Khalen K</b>\n\nYour password reset link (valid for 15 minutes, one-time):\n{url}\n\n"
          "The link opens the new-password form right away.\nIf you did not ask for a recovery, just ignore this "
          "message — your password stays the same.",
}
RESET_WAIT = {
    "kk": "⏳ Сілтеме жуырда жіберілді. Жаңасын {t} кейін сұрауға болады.",
    "ru": "⏳ Ссылка уже отправлена недавно. Новую можно запросить через {t}.",
    "en": "⏳ A link was sent recently. You can ask for a new one in {t}.",
}
RESET_NONE = {
    "kk": "⚠️ Бұл Telegram құпиясөзбен кіретін бірде-бір Khalen K аккаунтына расталмаған — қалпына келтіру мүмкін емес.",
    "ru": "⚠️ Этот Telegram не подтверждён ни в одном аккаунте Khalen K со входом по паролю — восстановление невозможно.",
    "en": "⚠️ This Telegram is not confirmed for any Khalen K account that signs in with a password — recovery is not possible.",
}
RESET_BANNED = {
    "kk": "⛔ Бұл чатқа байланыстырылған Khalen K аккаунтын әкімші мына себеппен бұғаттады: {reason}\n"
          "Құпиясөзді қалпына келтіру қолжетімсіз. Бұғаттауға шағымдану: https://t.me/khalen_k",
    "ru": "⛔ Аккаунт Khalen K, привязанный к этому чату, заблокирован администратором в связи с: {reason}\n"
          "Восстановление пароля недоступно. Обжаловать блокировку: https://t.me/khalen_k",
    "en": "⛔ The Khalen K account linked to this chat was blocked by the administrator for: {reason}\n"
          "Password recovery is not available. To appeal the block: https://t.me/khalen_k",
}
RESET_OLD = {
    "kk": "⚠️ Бұл қалпына келтіру сілтемесі ескірген. Сайттан немесе /reset командасымен жаңасын сұраңыз.",
    "ru": "⚠️ Эта ссылка восстановления устарела. Запросите новую на сайте или командой /reset.",
    "en": "⚠️ This recovery link is outdated. Ask for a new one on the website or with the /reset command.",
}
LANG_BUTTONS = {"kk": "🇰🇿 Қазақша", "ru": "🇷🇺 Русский", "en": "🇬🇧 English"}

T = {
    "choose_region": {
        "kk": "📍 SOS-сигналдарды алғыңыз келетін аймақты таңдаңыз:",
        "ru": "📍 Выберите регион, по которому хотите получать SOS-сигналы:",
        "en": "📍 Choose the region you want to receive SOS alerts for:",
    },
    "subscribed": {
        "kk": "✅ Жазылым ресімделді: <b>{region}</b>.\nОсы аймақта жаңа SOS-сигнал пайда болғанда, мен оны осы чатқа жіберемін.\n\n"
              "🔒 Тек чат нөмірі мен аймақ сақталады; /stop оларды бірден өшіреді.",
        "ru": "✅ Подписка оформлена: <b>{region}</b>.\nКогда в этом регионе появится новый SOS-сигнал, я пришлю его в этот чат.\n\n"
              "🔒 Хранятся только номер чата и регион; /stop удаляет их сразу.",
        "en": "✅ You are subscribed: <b>{region}</b>.\nWhenever a new SOS alert appears in this region, I will send it to this chat.\n\n"
              "🔒 Only the chat number and the region are stored; /stop deletes them at once.",
    },
    "unsubscribed": {
        "kk": "👋 Сіз жазылымнан бас тарттыңыз — чат нөмірі дерекқордан өшірілді.",
        "ru": "👋 Вы отписались — номер чата удалён из базы.",
        "en": "👋 You have unsubscribed — the chat number has been deleted from the database.",
    },
    "paused": {
        "kk": "🛠 «SOS: Құйрықтылар» модулі уақытша пысықталуда — жаңа жазылымдар қабылданбайды. /stop әрқашан жұмыс істейді.",
        "ru": "🛠 Модуль «SOS: Хвостатые» временно на доработке — новые подписки не принимаются. /stop работает всегда.",
        "en": "🛠 The “SOS: Paws” module is temporarily under revision — new subscriptions are not accepted. /stop always works.",
    },
    "not_subscribed": {
        "kk": "Бұл чат ешқандай аймаққа жазылмаған.",
        "ru": "Этот чат ни на какой регион не подписан.",
        "en": "This chat is not subscribed to any region.",
    },
    "help": {
        "kk": "🐾 «SOS: Құйрықтылар»\n{status}\n\n/start — тіл мен аймақты таңдау\n/region — аймақты ауыстыру\n/stop — жазылымнан бас тарту",
        "ru": "🐾 «SOS: Хвостатые»\n{status}\n\n/start — выбрать язык и регион\n/region — сменить регион\n/stop — отписаться",
        "en": "🐾 “SOS: Paws”\n{status}\n\n/start — choose a language and region\n/region — change the region\n/stop — unsubscribe",
    },
    "status_on": {"kk": "Жазылым: <b>{region}</b>", "ru": "Подписка: <b>{region}</b>", "en": "Subscription: <b>{region}</b>"},
    "status_off": {"kk": "Жазылым жоқ.", "ru": "Подписки нет.", "en": "No subscription."},
    "btn_change": {"kk": "🔁 Аймақты ауыстыру", "ru": "🔁 Сменить регион", "en": "🔁 Change region"},
    "btn_stop": {"kk": "🚫 Жазылымнан бас тарту", "ru": "🚫 Отписаться", "en": "🚫 Unsubscribe"},
    "btn_again": {"kk": "🔔 Қайта жазылу", "ru": "🔔 Подписаться снова", "en": "🔔 Subscribe again"},
    "btn_open": {"kk": "🔎 Сайттағы карточканы ашу", "ru": "🔎 Открыть карточку на сайте", "en": "🔎 Open the alert on the website"},
    "photos": {"kk": "📷 Сигналға фото тіркелген", "ru": "📷 К сигналу прикреплены фото", "en": "📷 Photos are attached to the alert"},
    "keep": {
        "kk": "Хабарландыру көмек көрсетілгенге дейін сақталады; жабылғаннан кейін байланыс деректері өшіріледі.",
        "ru": "Объявление хранится до оказания помощи; после закрытия фото-отчётом личный контакт стирается.",
        "en": "The alert remains active until help is provided; once closed with a photo report, personal contact details are erased.",
    },
}

CATEGORIES = mailer.CATEGORIES            # (kk, ru, en)
_SUFFIX = re.compile(r"\s+(облысы|область|Region)$")


def lang_of(code: str | None) -> str:
    code = (code or "").lower()[:2]
    return code if code in LANGS else ("ru" if code in ("be", "uk", "ky", "uz", "tg") else "en")


def region_name(code: str, lang: str) -> str:
    names = REGIONS.get(code)
    return names[LANGS.index(lang)] if names else code


def _short(code: str, lang: str) -> str:
    return _SUFFIX.sub("", region_name(code, lang))


# ---------------------------------------------------------------- keyboards
def kb_langs() -> dict:
    return {"inline_keyboard": [[{"text": LANG_BUTTONS[l], "callback_data": f"l:{l}"} for l in LANGS]]}


def kb_regions(lang: str) -> dict:
    buttons = [{"text": _short(c, lang), "callback_data": f"r:{lang}:{c}"} for c in REGIONS]
    return {"inline_keyboard": [buttons[i:i + 2] for i in range(0, len(buttons), 2)]}


def kb_subscribed(lang: str) -> dict:
    return {"inline_keyboard": [[{"text": T["btn_change"][lang], "callback_data": f"l:{lang}"}],
                                [{"text": T["btn_stop"][lang], "callback_data": f"s:{lang}"}]]}


def kb_again(lang: str) -> dict:
    return {"inline_keyboard": [[{"text": T["btn_again"][lang], "callback_data": f"l:{lang}"}]]}


# ---------------------------------------------------------------- Bot API
async def call(token: str, method: str, payload: dict) -> tuple[int, dict]:
    """POST one Bot API method. Returns (HTTP status, JSON body); never raises. Logs method+status only."""
    try:
        async with httpx.AsyncClient(timeout=15, transport=mailer._transport) as client:
            r = await client.post(f"{API}/bot{token}/{method}", json=payload)
        try:
            data = r.json()
        except ValueError:
            data = {}
        print("telegram:", method, r.status_code, flush=True)
        return r.status_code, data if isinstance(data, dict) else {}
    except httpx.HTTPError as e:
        print("telegram:", method, "error", type(e).__name__, flush=True)
        return 0, {}


async def send(token: str, chat_id: str, text: str, markup: dict | None = None) -> tuple[int, dict]:
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if markup:
        payload["reply_markup"] = markup
    return await call(token, "sendMessage", payload)


async def _edit(token: str, chat_id: str, message_id: int, text: str, markup: dict | None) -> None:
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True}
    if markup:
        payload["reply_markup"] = markup
    status, _ = await call(token, "editMessageText", payload)
    if status != 200:                                  # message too old / deleted -> just send a new one
        await send(token, chat_id, text, markup)


def is_gone(status: int, data: dict) -> bool:
    """The chat can no longer receive messages: bot blocked / kicked (403) or chat deleted (400)."""
    desc = str(data.get("description", "")).lower()
    return status == 403 or (status == 400 and ("chat not found" in desc or "user is deactivated" in desc))


# ---------------------------------------------------------------- the alert message
def alert_message(alert: dict, lang: str, url: str, has_photos: bool) -> tuple[str, dict]:
    lang = lang if lang in LANGS else "ru"
    i = LANGS.index(lang)
    cat = CATEGORIES.get(alert.get("category"), CATEGORIES["injured"])[i]
    lines = [f"🐾 <b>SOS · {_e(cat)}</b>",
             f"📍 <b>{_e(region_name(alert.get('region', ''), lang))}</b> — {_e(alert.get('landmark') or '')}",
             f"📝 {_e(alert.get('description') or '')}"]
    if alert.get("contact_info"):
        lines.append(f"📞 {_e(alert['contact_info'])}")
    if has_photos:
        lines.append(T["photos"][lang])
    lines.append(f"\n<i>{_e(T['keep'][lang])}</i>")
    markup = {"inline_keyboard": [[{"text": T["btn_open"][lang], "url": url}],
                                  [{"text": T["btn_stop"][lang], "callback_data": f"u:{lang}"}]]}
    return "\n".join(lines), markup


# ---------------------------------------------------------------- update handling
_START_ARG = re.compile(r"(?:(kk|ru|en)_)?([a-z]{2,4})")


def _paused(store) -> bool:
    """store.sos_paused() -> True while «SOS: Paws» is under revision (no new subscriptions; /stop still works)."""
    fn = getattr(store, "sos_paused", None)
    return bool(fn()) if callable(fn) else False


async def handle_update(upd: dict, token: str, store) -> None:
    """store.subscribe(chat_id, region, lang) / store.unsubscribe(chat_id) -> int / store.status(chat_id) -> (region, lang) | None
    / store.verify_account(token, chat_id) -> bool"""
    if "callback_query" in upd:
        await _on_callback(upd["callback_query"], token, store)
        return
    msg = upd.get("message")
    if not isinstance(msg, dict) or not isinstance(msg.get("chat"), dict) or "id" not in msg["chat"]:
        return
    chat_id = str(msg["chat"]["id"])
    private = msg["chat"].get("type") == "private"
    text = (msg.get("text") or "").strip()
    guess = lang_of((msg.get("from") or {}).get("language_code"))
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@", 1)[0].lower()
    current = store.status(chat_id)
    lang = current[1] if current and current[1] in LANGS else guess

    if cmd == "/start" and arg.strip().startswith("reg_"):
        # sign-up confirmation from the Khalen K registration form: t.me/<bot>?start=reg_<one-time token>
        res = store.verify_registration(arg.strip()[len("reg_"):], chat_id)
        text = {"ok": REG_CONFIRMED, "taken": VERIFY_TAKEN}.get(res, REG_BAD)
        await send(token, chat_id, text, kb_langs() if res == "ok" and not current else None)
    elif cmd == "/reset" or (cmd == "/start" and arg.strip() == "reset"):
        # password recovery v2: t.me/<bot>?start=reset or /reset -> a one-time 15-minute link to THIS chat only
        if not private:
            return
        res, value = store.reset_link(chat_id)
        if res == "ok":
            await send(token, chat_id, RESET_LINK[lang].format(url=value))
        elif res == "wait":
            await send(token, chat_id, RESET_WAIT[lang].format(t=f"{int(value) // 60:02d}:{int(value) % 60:02d}"))
        elif res == "banned":
            await send(token, chat_id, RESET_BANNED[lang].format(reason=html.escape(str(value))))  # parse_mode HTML
        else:
            await send(token, chat_id, RESET_NONE[lang])
    elif cmd == "/start" and arg.strip().startswith("reset_"):
        await send(token, chat_id, RESET_OLD[lang])      # a v1 link (6-digit codes) — no longer used
    elif cmd == "/start" and arg.strip().startswith("verify_"):
        # account confirmation from the Khalen K profile: t.me/<bot>?start=verify_<one-time token>
        res = store.verify_account(arg.strip()[len("verify_"):], chat_id)
        text = {"ok": VERIFIED, "taken": VERIFY_TAKEN}.get(res, VERIFY_BAD)
        await send(token, chat_id, text, kb_langs() if res == "ok" and not current else None)
    elif cmd == "/start":
        m = _START_ARG.fullmatch(arg.strip().lower())
        if m and m.group(2) in REGIONS and _paused(store):
            await send(token, chat_id, T["paused"][m.group(1) or guess])
        elif m and m.group(2) in REGIONS:               # deep link from the website: t.me/<bot>?start=ru_ala
            lang = m.group(1) or guess
            store.subscribe(chat_id, m.group(2), lang)
            await send(token, chat_id, T["subscribed"][lang].format(region=_e(region_name(m.group(2), lang))), kb_subscribed(lang))
        else:
            await send(token, chat_id, GREETING, kb_langs())
    elif cmd in ("/stop", "/unsubscribe"):
        removed = store.unsubscribe(chat_id)
        await send(token, chat_id, T["unsubscribed" if removed else "not_subscribed"][lang], kb_again(lang))
    elif cmd in ("/region", "/regions", "/settings"):
        await send(token, chat_id, T["choose_region"][lang], kb_regions(lang))
    elif cmd == "/help" or (private and text):
        status = (T["status_on"][lang].format(region=_e(region_name(current[0], lang))) if current else T["status_off"][lang])
        await send(token, chat_id, T["help"][lang].format(status=status), kb_subscribed(lang) if current else kb_langs())
    # anything else in groups is ignored (no spam in shelter chats)


async def _on_callback(cq: dict, token: str, store) -> None:
    data = str(cq.get("data") or "")
    if cq.get("id"):
        await call(token, "answerCallbackQuery", {"callback_query_id": cq["id"]})
    msg = cq.get("message") or {}
    if not isinstance(msg.get("chat"), dict) or "id" not in msg["chat"]:
        return
    chat_id, message_id = str(msg["chat"]["id"]), msg.get("message_id")
    parts = data.split(":")
    lang = parts[1] if len(parts) > 1 and parts[1] in LANGS else "ru"
    if parts[0] == "l" and len(parts) == 2:
        await _edit(token, chat_id, message_id, T["choose_region"][lang], kb_regions(lang))
    elif parts[0] == "r" and len(parts) == 3 and parts[2] in REGIONS and _paused(store):
        await _edit(token, chat_id, message_id, T["paused"][lang], None)
    elif parts[0] == "r" and len(parts) == 3 and parts[2] in REGIONS:
        store.subscribe(chat_id, parts[2], lang)
        await _edit(token, chat_id, message_id, T["subscribed"][lang].format(region=_e(region_name(parts[2], lang))),
                    kb_subscribed(lang))
    elif parts[0] in ("s", "u") and len(parts) == 2:
        removed = store.unsubscribe(chat_id)
        text = T["unsubscribed" if removed else "not_subscribed"][lang]
        if parts[0] == "u":            # pressed under an alert: keep the alert readable, answer below it
            await send(token, chat_id, text, kb_again(lang))
        else:                          # pressed under the settings message: update it in place
            await _edit(token, chat_id, message_id, text, kb_again(lang))
