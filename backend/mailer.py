"""E-mail via the Resend HTTPS API (no SMTP) + trilingual templates for SOS: Paws.

Codes, subscription confirmations, invitations and the test e-mail are PLAIN TEXT only (no HTML part):
no banners, cards, coloured buttons or tracking — a first contact reads like a personal letter, so Gmail
files it in «Inbox», not «Promotions». Links stand on their own lines; mail clients make them clickable.
SOS alerts alone get text/plain + the simplest HTML (white, system font, <hr> between languages) with
tiny inline photos (cid:sos1 / cid:sos2) — no remote images, no tracking.

Zero-Log: nothing here prints addresses or message texts — only the fact of sending, the HTTP
status and Resend's message id."""
import html
import os

import httpx

RESEND_URL = "https://api.resend.com/emails"
RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
# one sender for every e-mail (codes, SOS alerts, invitations, the test e-mail)
DEFAULT_FROM = "Khalen K <admin@khalen-k.com>"
RESEND_FROM = (os.environ.get("RESEND_FROM", "") or os.environ.get("RESEND_FROM_EMAIL", "")).strip().strip('"') or DEFAULT_FROM
SITE = "https://khalen-k.com"
_transport = None          # tests plug an httpx.MockTransport in here


def enabled() -> bool:
    return bool(RESEND_API_KEY)


def _log(event: str, **kw) -> None:
    print("mail:", event, " ".join(f"{k}={v}" for k, v in kw.items()), flush=True)


async def send_email(to: str, subject: str, text_body: str, unsubscribe_url: str | None = None,
                     attachments: list[dict] | None = None, html_body: str | None = None) -> dict:
    """Send one message: always text/plain; an HTML part only when html_body is given (SOS alerts).
    Attachments: [{"filename", "content" (base64), "content_id"? (inline, <img src="cid:…">)}].
    Returns {"ok", "status", "id"}; never raises."""
    if not enabled():
        _log("skipped", reason="no_api_key")
        return {"ok": False, "status": None, "id": None}
    payload = {"from": RESEND_FROM, "to": [to], "subject": subject, "text": text_body}
    if html_body:
        payload["html"] = html_body
    if attachments:
        payload["attachments"] = [{k: a[k] for k in ("filename", "content", "content_id") if a.get(k)}
                                  for a in attachments]
    if unsubscribe_url:
        payload["headers"] = {"List-Unsubscribe": f"<{unsubscribe_url}>",
                              "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    try:
        async with httpx.AsyncClient(timeout=15, transport=_transport) as client:
            r = await client.post(RESEND_URL, json=payload,
                                  headers={"Authorization": f"Bearer {RESEND_API_KEY}"})
        ok = 200 <= r.status_code < 300
        msg_id = None
        if ok:
            try:
                msg_id = r.json().get("id")
            except ValueError:
                pass
        _log("sent" if ok else "failed", status=r.status_code, id=msg_id)
        return {"ok": ok, "status": r.status_code, "id": msg_id}
    except httpx.HTTPError as e:
        _log("error", type=type(e).__name__)
        return {"ok": False, "status": None, "id": None}


# ---------------------------------------------------------------- templates (plain text)
CATEGORIES = {
    "injured": ("Жараланған / көмек қажет", "Ранен / нужна помощь", "Injured / needs help"),
    "lost": ("Жоғалды", "Потерялся", "Lost"),
    "found": ("Табылды", "Найден", "Found"),
    "adopt": ("Үй іздейді", "Ищет дом", "Needs a home"),
}
LANG_IDX = {"kk": 0, "ru": 1, "en": 2}
CONTACT = "halen06@mail.ru"
# Last line of EVERY e-mail: the sender address does not receive replies (Resend only sends)
NOREPLY = {
    "ru": f"Это автоматическое письмо — отвечать на него не нужно, ответы на этот адрес не доставляются. "
          f"Для связи с инициативой Khalen K: {CONTACT}",
    "kk": f"Бұл автоматты түрде жіберілген хат — оған жауап берудің қажеті жоқ, бұл мекенжайға жауаптар қабылданбайды. "
          f"Khalen K бастамасымен байланыс: {CONTACT}",
    "en": f"This is an automated message — please do not reply, as replies to this address are not received. "
          f"Contact Khalen K initiative: {CONTACT}",
}


APPEAL_URL = "https://t.me/khalen_kk"


def _noreply(*langs: str) -> str:
    """The no-reply note in the letter's language(s): one language for an invitation, ҚАЗ / РУС / ENG otherwise."""
    return "\n".join(NOREPLY[lang] for lang in (langs or ("ru", "kk", "en")))


def _one_line(value) -> str:
    """User text goes into a plain-text e-mail: collapse whitespace/newlines (no fake headers or links
    pushed onto lines of their own)."""
    return " ".join(str(value or "").split())


def verify_email(region: tuple, verify_url: str, unsubscribe_url: str) -> tuple[str, str]:
    """Self-subscription to SOS alerts by e-mail: confirm the address (double opt-in)."""
    kk, ru, en = region
    subject = "Khalen K: подтвердите подписку / жазылымды растаңыз"
    text = (f"Здравствуйте!\n\n"
            f"Вы подписались на SOS-сигналы «SOS: Хвостатые» по региону {ru}. "
            f"Подтвердите адрес, чтобы получать их.\n\n"
            f"Сәлеметсіз бе! «SOS: Құйрықтылар» хабарламаларына жазылуды растаңыз ({kk}).\n\n"
            f"Hello! Please confirm your subscription to “SOS: Paws” alerts for {en}.\n\n"
            f"Подтвердить / Растау / Confirm:\n{verify_url}\n\n"
            f"Если вы не подписывались, просто проигнорируйте это письмо.\n"
            f"Егер сіз жазылмаған болсаңыз, хатты елемеңіз. If you did not subscribe, just ignore this e-mail.\n\n"
            f"Отписаться / Бас тарту / Unsubscribe:\n{unsubscribe_url}\n\n"
            f"Khalen K\n{SITE}\n\n{_noreply()}\n")
    return subject, text


_INVITE = {
    "ru": {
        "subject": "Приглашение в волонтёрскую сеть Khalen K",
        "hello": "Здравствуйте",
        "body": ("Я основатель волонтёрской инициативы Khalen K. Приглашаю вас присоединиться к нашей сети помощи "
                 "животным в регионе {region}: когда рядом появится срочный SOS-сигнал, вам сразу придёт короткое "
                 "письмо с ориентиром и ссылкой на фото. Никакого спама и коммерции."),
        "confirm_intro": "Если готовы помогать, подтвердите участие — после этого начнут приходить сигналы. "
                         "Ссылка действует 7 дней.",
        "confirm": "Подтвердить участие",
        "unsub_intro": "Если сейчас неактуально, отпишитесь в один клик — больше писем не будет.",
        "unsub": "Отписаться",
        "bye": "С уважением,\nоснователь Khalen K",
    },
    "kk": {
        "subject": "Khalen K еріктілер желісіне шақыру",
        "hello": "Сәлеметсіз бе",
        "body": ("Мен — Khalen K еріктілер бастамасының негізін қалаушымын. Сізді {region} өңіріндегі жануарларға "
                 "көмек желімізге қосылуға шақырамын: жақын жерде шұғыл SOS-сигнал пайда болғанда, сізге бағдар мен "
                 "фотоға сілтемесі бар қысқа хат бірден келеді. Спам да, коммерция да жоқ."),
        "confirm_intro": "Көмектесуге дайын болсаңыз, қатысуыңызды растаңыз — содан кейін сигналдар келе бастайды. "
                         "Сілтеме 7 күн жарамды.",
        "confirm": "Қатысуды растау",
        "unsub_intro": "Қазір өзекті болмаса, бір рет басып бас тартыңыз — басқа хат келмейді.",
        "unsub": "Бас тарту",
        "bye": "Құрметпен,\nKhalen K негізін қалаушы",
    },
    "en": {
        "subject": "An invitation to the Khalen K volunteer network",
        "hello": "Hello",
        "body": ("I’m the founder of the Khalen K volunteer initiative. I’d like to invite you to join our "
                 "animal-help network in {region}: when an urgent SOS alert appears nearby, you’ll get a short "
                 "e-mail with the landmark and a link to the photos right away. No spam, nothing commercial."),
        "confirm_intro": "If you’re ready to help, please confirm — alerts start only after that. "
                         "The link is valid for 7 days.",
        "confirm": "Confirm participation",
        "unsub_intro": "If it’s not the right time, unsubscribe in one click — no more e-mails.",
        "unsub": "Unsubscribe",
        "bye": "Kind regards,\nfounder of Khalen K",
    },
}


def invite_email(region: tuple, label: str, confirm_url: str, unsubscribe_url: str,
                 lang: str = "ru") -> tuple[str, str]:
    """A shelter / volunteer added by the administrator: a short, warm, personal plain-text letter from
    the founder, in the language the administrator was using. Alerts start only after «Confirm»
    (double opt-in); one-click unsubscribe (also in the List-Unsubscribe header)."""
    lang = lang if lang in _INVITE else "ru"
    t = _INVITE[lang]
    name = _one_line(label)
    hello = f"{t['hello']}, {name}!" if name else f"{t['hello']}!"
    text = (f"{hello}\n\n"
            f"{t['body'].format(region=region[LANG_IDX.get(lang, 1)])}\n\n"
            f"{t['confirm_intro']}\n"
            f"{t['confirm']}: {confirm_url}\n\n"
            f"{t['unsub_intro']}\n"
            f"{t['unsub']}: {unsubscribe_url}\n\n"
            f"{t['bye']}\n{SITE}\n\n{_noreply(lang)}\n")
    return t["subject"], text


def code_email(code: str) -> tuple[str, str]:
    """6-digit code that confirms the e-mail of a Khalen K account (valid 15 minutes)."""
    subject = f"Код подтверждения Khalen K: {code}"
    text = (f"Ваш код подтверждения Khalen K: {code}\n"
            f"Khalen K растау коды: {code}\n"
            f"Your Khalen K confirmation code: {code}\n\n"
            f"Код действует 15 минут. · 15 минут ішінде жарамды. · Valid for 15 minutes.\n\n"
            f"Сервер не хранит ваш e-mail — только его необратимый хеш.\n"
            f"Сервер e-mail-ыңызды сақтамайды — тек оның қайтымсыз хешін.\n"
            f"The server does not store your e-mail — only its irreversible hash.\n\n"
            f"Если вы не запрашивали код, просто проигнорируйте письмо.\n"
            f"Егер сіз сұрамаған болсаңыз, хатты елемеңіз. If you did not request it, ignore this e-mail.\n\n"
            f"Khalen K\n{SITE}\n\n{_noreply()}\n")
    return subject, text


def ban_email(reason: str) -> tuple[str, str]:
    """Sent INSTEAD of a reset link when a blocked account asks for password recovery: plain text only (no HTML),
    KZ / RU / EN, the administrator's (already anonymised) reason and the appeal contact. A service e-mail, not a
    mailing: no List-Unsubscribe. The address lives only in memory for this one send."""
    why = _one_line(reason) or "—"
    subject = "Khalen K: аккаунт заблокирован / аккаунт бұғатталды / account blocked"
    text = (f"Здравствуйте! Поступил запрос на восстановление пароля Khalen K для аккаунта, привязанного к этому адресу.\n"
            f"khalen заблокировал ваш аккаунт на khalen-k.com.\nПричина: {why}\n"
            f"Восстановление пароля недоступно. Обжаловать блокировку: {APPEAL_URL}\n\n"
            f"Сәлеметсіз бе! Осы мекенжайға байланыстырылған Khalen K аккаунтының құпиясөзін қалпына келтіру сұралды.\n"
            f"khalen сіздің khalen-k.com аккаунтыңызды бұғаттады.\nСебебі: {why}\n"
            f"Құпиясөзді қалпына келтіру қолжетімсіз. Бұғаттауға шағымдану: {APPEAL_URL}\n\n"
            f"Hello! Password recovery was requested for the Khalen K account linked to this address.\n"
            f"khalen blocked your account on khalen-k.com.\nReason: {why}\n"
            f"Password recovery is not available. To appeal the block: {APPEAL_URL}\n\n"
            f"Сервер не хранит ваш e-mail — только его необратимый хеш.\n"
            f"Сервер e-mail-ыңызды сақтамайды — тек оның қайтымсыз хешін.\n"
            f"The server does not store your e-mail — only its irreversible hash.\n\n"
            f"Khalen K\n{SITE}\n\n{_noreply()}\n")
    return subject, text


def reset_email(link: str) -> tuple[str, str]:
    """One-time link that opens the new-password form of a Khalen K account (valid 15 minutes). A service e-mail,
    not a mailing: no List-Unsubscribe."""
    subject = "Khalen K: смена пароля / құпиясөзді ауыстыру / password reset"
    text = (f"Здравствуйте! Чтобы задать новый пароль Khalen K, откройте ссылку:\n"
            f"Сәлеметсіз бе! Khalen K жаңа құпиясөзін орнату үшін сілтемені ашыңыз:\n"
            f"Hello! To set a new Khalen K password, open the link:\n\n"
            f"{link}\n\n"
            f"Ссылка одноразовая и действует 15 минут.\n"
            f"Сілтеме бір рет қолданылады және 15 минут жарамды.\n"
            f"The link is one-time and valid for 15 minutes.\n\n"
            f"Сервер не хранит ваш e-mail — только его необратимый хеш.\n"
            f"Сервер e-mail-ыңызды сақтамайды — тек оның қайтымсыз хешін.\n"
            f"The server does not store your e-mail — only its irreversible hash.\n\n"
            f"Если вы не запрашивали восстановление, просто проигнорируйте письмо — пароль не изменится.\n"
            f"Егер сіз сұрамаған болсаңыз, хатты елемеңіз — құпиясөз өзгермейді.\n"
            f"If you did not ask for it, ignore this e-mail — your password stays the same.\n\n"
            f"Khalen K\n{SITE}\n\n{_noreply()}\n")
    return subject, text


# Footer of every SOS e-mail: alerts have no time limit; the contact is erased once closed with a photo report
KEEP_NOTE = ("Объявление хранится до оказания помощи; после закрытия фото-отчётом личный контакт стирается.\n"
             "Хабарландыру көмек көрсетілгенге дейін сақталады; жабылғаннан кейін байланыс деректері өшіріледі.\n"
             "The alert remains active until help is provided; once closed with a photo report, "
             "personal contact details are erased.")


_FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"
_IMG = "max-width:100%; height:auto; border-radius:6px; margin-top:8px;"


def _sos_html(cat: tuple, region: tuple, fields: list, attached: int, card: str, unsubscribe_url: str) -> str:
    """The simplest possible HTML for an SOS alert: white background, system font, <hr> between the
    ҚАЗ / РУС / ENG blocks, photos inline via cid:sos1 / cid:sos2, plain text links. No banners, colours,
    shadows, buttons, tracking pixels or remote images."""
    e = html.escape
    names = {"kk": ("ҚАЗ", "Шұғыл SOS-сигнал", "Өңір", "Санат", ("Бағдар", "Сипаттама", "Байланыс")),
             "ru": ("РУС", "Срочный SOS-сигнал", "Регион", "Категория", ("Ориентир", "Описание", "Контакт для связи")),
             "en": ("ENG", "Urgent SOS alert", "Region", "Category", ("Landmark", "Description", "Contact"))}
    blocks = []
    for i, lang in enumerate(("kk", "ru", "en")):
        tag, head, r_label, c_label, f_labels = names[lang]
        rows = [f"<b>{tag}</b> · {e(head)}", f"{r_label}: {e(region[i])}", f"{c_label}: {e(cat[i])}"]
        rows += [f"{n}: {e(value)}" for n, (_, value) in zip(f_labels, fields) if value]
        blocks.append('<p style="margin:0 0 4px">' + "<br>\n".join(rows) + "</p>")
    imgs = "".join(f'<img src="cid:sos{i}" alt="SOS {i}" style="{_IMG}"><br>\n' for i in range(1, attached + 1))
    return (f'<!doctype html><html><head><meta charset="utf-8"></head>\n'
            f'<body style="margin:0; padding:12px; background:#ffffff;">\n'
            f'<div style="font-family: {_FONT}; font-size: 15px; color: #111; max-width: 560px; line-height:1.5;">\n'
            + '\n<hr style="border:0; border-top:1px solid #ddd; margin:12px 0;">\n'.join(blocks)
            + (f"\n<div>{imgs}</div>" if imgs else "")
            + '\n<hr style="border:0; border-top:1px solid #ddd; margin:12px 0;">\n'
            f'<p style="margin:0 0 8px">Карточка / Карточканы ашу / Open the alert: <a href="{e(card)}" style="color:#111;">{e(card)}</a></p>\n'
            f'<p style="margin:0 0 8px; color:#555; font-size:13px;">{e(KEEP_NOTE).replace(chr(10), "<br>")}</p>\n'
            f'<p style="margin:0; font-size:13px;"><a href="{e(unsubscribe_url)}" style="color:#555;">'
            f'Отписаться / Бас тарту / Unsubscribe</a></p>\n'
            f'<p style="margin:12px 0 0; color:#555; font-size:13px;">{e(_noreply("kk", "ru", "en")).replace(chr(10), "<br>")}</p>\n'
            f'</div></body></html>')


def sos_email(alert: dict, region: tuple, unsubscribe_url: str, attached: int = 0) -> tuple[str, str, str]:
    """An urgent alert to confirmed volunteers / shelters in ҚАЗ / РУС / ENG: (subject, text/plain, minimal HTML).
    `attached` = how many tiny EXIF/GPS-free photo copies go along inline (cid:sos1, cid:sos2)."""
    cat = CATEGORIES.get(alert["category"], CATEGORIES["injured"])
    kk, ru, en = region
    subject = f"SOS: {cat[1]} — {ru}"
    card = f"{SITE}/#sos/signal/{int(alert['id'])}" if alert.get("id") else f"{SITE}/#sos"   # the alert's own page
    fields = [(key, _one_line(alert.get(key))) for key in ("landmark", "description", "contact_info")]
    labels = {
        "kk": ("ҚАЗ", "Шұғыл SOS-сигнал", ("Бағдар", "Сипаттама", "Байланыс"),
               "Жануардың фотосы хатқа тіркелген", "Сайттағы карточка"),
        "ru": ("РУС", "Срочный SOS-сигнал", ("Ориентир", "Описание", "Контакт"),
               "Фото животного — во вложении к письму", "Карточка на сайте"),
        "en": ("ENG", "Urgent SOS alert", ("Landmark", "Description", "Contact"),
               "Photos of the animal are attached to this e-mail", "The alert on the website"),
    }
    blocks = []
    for lang, name, place in (("kk", cat[0], kk), ("ru", cat[1], ru), ("en", cat[2], en)):
        tag, head, names, photo_line, card_line = labels[lang]
        lines = [f"{tag} · {head}: {name} — {place}"]
        lines += [f"{n}: {value}" for n, (_, value) in zip(names, fields) if value]
        if attached:
            lines.append(f"{photo_line} ({attached}).")
        lines.append(f"{card_line}:")
        lines.append(card)
        blocks.append("\n".join(lines))
    text = ("\n\n".join(blocks) + f"\n\n{KEEP_NOTE}\n\n"
            f"Отписаться / Бас тарту / Unsubscribe:\n{unsubscribe_url}\n\nKhalen K\n{SITE}\n\n"
            f"{_noreply('kk', 'ru', 'en')}\n")
    return subject, text, _sos_html(cat, region, fields, attached, card, unsubscribe_url)


def test_email() -> tuple[str, str]:
    subject = "Khalen K: тестовое письмо"
    text = ("Почта через Resend работает.\n"
            "Resend арқылы пошта жұмыс істеп тұр.\n"
            "E-mail delivery via Resend is working.\n\n"
            f"Khalen K\n{SITE}\n\n{_noreply()}\n")
    return subject, text
