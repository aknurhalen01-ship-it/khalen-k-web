"""Semantic choice of the legal tactic: the situation's vector, not the agency's name.

Three tactics, each a centroid of synthetic prototype situations embedded with rubert-tiny2 (cached in memory once):
  coercion  — on-the-spot enforcement (a stop, a protocol, a fine, detention, a search): remarks in the protocol,
              an open audio / video record, a copy, a short appeal term;
  inaction  — a body does not act (application not accepted, silence, an oral refusal, a formal brush-off): written
              record + registration number, art. 76 term, complaint to the higher body (art. 91 APPC), prosecutor,
              administrative claim (art. 102) — the same for the police, an akimat, the tax office …;
  property  — money / property / contract (damage, money not returned, a poor service, unpaid wages): a written
              claim (претензия), proof of payment, then court.
classify() returns (tactic, confidence margin); without the model a small lexical fallback decides."""
import re

L = lambda lang, ru, kz: kz if lang == "kz" else ru  # noqa: E731

PROTO = {   # synthetic situations; deliberately WITHOUT agency names — the predicate decides, not the institution
    "coercion": ["меня остановили и составили протокол", "оштрафовали на месте за нарушение", "задержали и доставили в отдел",
                 "провели досмотр машины без понятых", "выписали штраф прямо на улице", "требуют подписать протокол на месте",
                 "изъяли документы при проверке", "тоқтатып хаттама толтырды", "айыппұл салды"],
    "inaction": ["не отвечают на моё заявление уже месяц", "не приняли заявление и отказали устно",
                 "прислали формальную отписку вместо ответа", "бездействуют и не реагируют на сообщение",
                 "игнорируют обращение", "заявление не зарегистрировали", "волокита с выдачей справки",
                 "отказали в выдаче справки без объяснения причин", "өтінішіме жауап бермейді", "жолданымды қабылдамады"],
    "property": ["не вернули деньги за товар", "причинили ущерб имуществу", "некачественно оказали услугу",
                 "не выплатили долг по договору", "задерживают зарплату", "затопили квартиру",
                 "не платят страховое возмещение", "ақшамды қайтармады", "мүлкіме зиян келтірді"],
}
_LEX = {
    "coercion": r"протокол|штраф|оштраф|задерж\w* (меня|нас|его|её)|задержал|досмотр|обыск|остановил|изъял|патрул|хаттама|айыппұл",
    "inaction": r"не отвеча|не ответил|молчат|бездейств|не реагир|отписк|не приня|не зарегистр|игнорир|волокит|устно отказ|"
                r"отказал\w* (в выдаче|принять)|жауап бермей|қабылдамады|әрекетсіз",
    "property": r"деньг|ущерб|долг|зарплат|товар|услуг|возмещ|затопил|ақша|зиян|жалақы",
}
MARGIN = 0.03
_cent = None


def _centroids():
    global _cent
    if _cent is None:
        from engine import embedder
        np = embedder.get().np
        c = {}
        for k, texts in PROTO.items():
            v = embedder.embed(texts).mean(axis=0)
            c[k] = v / (np.linalg.norm(v) or 1.0)
        _cent = c
    return _cent


def warm() -> None:
    try:
        from engine import embedder
        if embedder.available():
            _centroids()
    except Exception:  # noqa: BLE001
        pass


def lexical(text: str):
    low = (text or "").lower()
    n = {k: len(re.findall(rx, low)) for k, rx in _LEX.items()}
    best = max(n, key=n.get)
    return (best, 1.0) if n[best] else (None, 0.0)


def classify(text: str):
    """(tactic | None, margin between the best and the second centroid)."""
    try:
        from engine import embedder
        if not embedder.available():
            return lexical(text)
        v = embedder.embed([text])[0]
        sims = sorted(((float(c @ v), k) for k, c in _centroids().items()), reverse=True)
        return sims[0][1], sims[0][0] - sims[1][0]
    except Exception:  # noqa: BLE001 — the tactic degrades to the lexical choice, never fails
        return lexical(text)


STEPS = {
    "coercion": [("Спросите фамилию, должность и основание действий сотрудника; можно вести видеозапись открыто.",
                  "Қызметкердің тегін, лауазымын және әрекет негізін сұраңыз; ашық бейнежазба жүргізуге болады."),
                 ("Ничего не подписывайте не прочитав. Если не согласны — так и напишите в протоколе: «не согласен» и свои "
                  "объяснения; попросите копию.", "Оқымай қол қоймаңыз. Келіспесеңіз — хаттамаға «келіспеймін» деп, "
                  "түсініктемеңізді жазыңыз; көшірмесін сұраңыз."),
                 ("Постановление можно обжаловать — срок короткий, лучше не откладывать.",
                  "Қаулыға шағым жасауға болады — мерзімі қысқа, кейінге қалдырмаңыз.")],
    "inaction": [("Зафиксируйте обращение письменно: eOtinish или канцелярия органа, сохраните номер регистрации или талон о "
                  "принятии — с этой даты идёт срок ответа, 15 рабочих дней (ст. 76 АППК РК).",
                  "Жолданымды жазбаша тіркеңіз: eOtinish немесе органның кеңсесі, тіркеу нөмірін не қабылдау талонын сақтаңыз — "
                  "жауап мерзімі осы күннен, 15 жұмыс күні (ӘРПК 76-бап)."),
                 ("Нет ответа в срок или пришла отписка — жалоба в вышестоящий орган через орган, давший ответ (ст. 91 АППК РК); "
                  "параллельно можно обратиться в прокуратуру.",
                  "Мерзімінде жауап болмаса не сылтау жауап келсе — жауап берген орган арқылы жоғары тұрған органға шағым "
                  "(ӘРПК 91-бап); қатар прокуратураға жүгінуге болады."),
                 ("Если и это не помогло — административный иск в суд (ст. 102 АППК РК) после досудебного обжалования.",
                  "Бұл да көмектеспесе — сотқа дейінгі шағымнан кейін сотқа әкімшілік талап (ӘРПК 102-бап).")],
    "property": [("Соберите доказательства: чек или выписку об оплате, договор, переписку, фото повреждений.",
                  "Дәлелдерді жинаңыз: төлем чегі не үзінді, шарт, хат алмасу, зақымның фотосы."),
                 ("Направьте письменную претензию с требованием и сроком исполнения; второй экземпляр — с отметкой о принятии.",
                  "Талабы мен орындау мерзімі көрсетілген жазбаша талап-арыз жіберіңіз; екінші данасына қабылдау белгісін қойдырыңыз."),
                 ("Нет ответа или отказ — обращение в уполномоченный орган или иск в суд.",
                  "Жауап болмаса не бас тартса — уәкілетті органға өтініш не сотқа талап.")],
}
ASK = {
    "coercion": (("Уже составили протокол или вынесли постановление?", "Хаттама толтырылды ма, әлде қаулы шықты ма?"),
                 [("Есть постановление", "Қаулы бар"), ("Только протокол", "Тек хаттама")]),
    "inaction": (("Есть ли у вас номер регистрации обращения или письменный ответ?",
                  "Жолданымның тіркеу нөмірі не жазбаша жауап бар ма?"),
                 [("Есть номер регистрации", "Тіркеу нөмірі бар"), ("Есть письменный ответ", "Жазбаша жауап бар"),
                  ("Ничего не дали", "Ештеңе бермеді")]),
    "property": (("Есть ли подтверждение оплаты или договор?", "Төлем растамасы не шарт бар ма?"),
                 [("Есть чек / договор", "Чек / шарт бар"), ("Документов нет", "Құжат жоқ")]),
}
# the scenario's own tactic: what its hand-written steps already cover (no override when the situation matches it)
NATIVE = {"police": "coercion", "akimat": "inaction", "consumer": "property", "salary": "property", "damage": "property",
          "fraud": "property", "traffic": "property", "alimony": "property", "enforcement": "coercion"}
PUBLIC_BODIES = ("police", "akimat", "enforcement", "education", "medical")   # where the APPK RK governs inaction


def for_scenario(topic: str, text: str):
    """The tactic to use instead of the scenario's own steps, or None to keep them."""
    tactic, margin = classify(text)
    native = NATIVE.get(topic)
    if tactic and native and tactic != native and margin >= MARGIN:
        return tactic
    return None
