"""«Реальное решение или скрытая отписка»: how much SUBSTANCE a paragraph of a state body's answer carries.

A well-formatted answer (letterhead, signature, the art. 80 appeal clause) can still decide nothing: it retells
general norms, «принято к сведению», «разъясняем порядок», «рекомендуем обратиться». What counts is an ACT on the
applicant's facts: an inspection held, a decision taken, a deadline set, a sum paid, a defect removed, a reasoned
answer on the merits.

    substance(par) = lexical (pymorphy3 lemmas of actions / boilerplate + concrete markers: dates, numbers, sums)
                   + semantic (rubert-tiny2 INT8: cos to the «decided» centroid − cos to the «brush-off» centroid)
No network; synthetic prototypes only (no personal data); the centroids are computed once per process."""
import re

from engine.text import lemmas

# synthetic prototypes — no real letters, no names
DECIDED = [
    "по вашему обращению проведена проверка, нарушение подтвердилось, подрядчику выдано предписание устранить его до 20 марта",
    "принято решение о выдаче вам справки, документ направлен на вашу электронную почту",
    "ремонт кровли включён в план работ и будет выполнен в апреле, ответственным назначен начальник отдела",
    "перерасчёт произведён, излишне начисленная сумма 12 400 тенге возвращена на ваш счёт",
    "по результатам выезда установлено, что освещение не работало из-за обрыва кабеля; кабель заменён 5 мая",
    "ваше заявление удовлетворено: земельный участок предоставлен, постановление акимата приложено",
    "в отношении виновного должностного лица применено дисциплинарное взыскание",
    "вы восстановлены в очереди на жильё под номером 214 с даты первичной постановки",
]
BRUSHOFF = [
    "разъясняем, что в соответствии с законодательством данный вопрос регулируется нормами действующего законодательства",
    "ваше обращение рассмотрено и принято к сведению",
    "сообщаем, что вопрос находится на контроле и будет рассмотрен по мере поступления финансирования",
    "рекомендуем обратиться в соответствующий уполномоченный орган в установленном законодательством порядке",
    "согласно статье закона государственный орган осуществляет свою деятельность в пределах компетенции",
    "доводим до вашего сведения, что порядок рассмотрения обращений установлен кодексом",
    "в случае несогласия вы вправе обжаловать ответ в вышестоящий орган или в суд",
    "информация будет учтена в дальнейшей работе",
]

# lemmas of a real act on the applicant's facts (pymorphy3 normal forms)
_ACT = {"провести", "проверка", "выдать", "направить", "назначить", "установить", "выявить", "устранить", "заменить",
        "начислить", "перечислить", "вернуть", "возвратить", "восстановить", "отремонтировать", "ремонт", "вынести",
        "составить", "удовлетворить", "включить", "зарегистрировать", "произвести", "выполнить", "предоставить",
        "привлечь", "взыскание", "предписание", "перерасчёт", "перерасчет", "демонтировать", "обследование", "выезд",
        "отменить", "аннулировать", "исправить", "оплатить", "выплатить", "подключить", "запланировать", "постановление",
        "решение", "приказ", "акт", "протокол", "приложить", "прилагаться", "прилагать", "расчёт", "расчет", "тексеру",
        "берілді", "жөнделді", "шешім"}
# boilerplate: phrases, not single words (a «решение» inside «принято решение» is an act; «в соответствии с» is not)
_BOILER = re.compile(
    r"разъясня|принят\w* к сведени|доводим до (вашего )?сведени|сообщаем,? что|в соответствии с|согласно\s+(ст|стать|пункт|п\.|"
    r"закон|кодекс|правил|приказ|постановлен|налогов|норм)|в установленном (законодательством )?порядке|в порядке,? установленном|рекомендуем обратиться|вправе обратиться|"
    r"(находится|взят\w*) на контрол|по мере (поступлен|выделен|финансир)|в пределах (своей )?компетенц|будет учтен|"
    r"в рамках действующего законодательства|законодательством (РК |Республики Казахстан )?(предусмотрен|установлен)|"
    r"регулиру\w+ (нормами|законодательств)|не входит в компетенц|не относится к компетенц|в случае несогласия|"
    r"түсіндіреміз|назарға алынды|заңнамаға сәйкес|белгіленген тәртіппен", re.I)
# concrete markers: a date, a number with a unit, a document number, a sum
_CONCRETE = re.compile(r"\b\d{1,2}[./]\d{1,2}[./]\d{2,4}\b|\b\d{1,2}\s+(январ|феврал|марта|апрел|ма[яй]|июн|июл|август|сентябр|"
                       r"октябр|ноябр|декабр)|\b\d[\d\s]*(тенге|тг|₸|м²|кв\.?\s?м|шт|%|дн|рабочих)|№\s?\d|\b\d{3,}\b", re.I)

_cent = None


def _centroids():
    global _cent
    if _cent is None:
        from engine import embedder
        np = embedder.get().np
        out = []
        for texts in (DECIDED, BRUSHOFF):
            v = embedder.embed(texts).mean(axis=0)
            out.append(v / (np.linalg.norm(v) or 1.0))
        _cent = tuple(out)
    return _cent


def semantic(text: str) -> float | None:
    """cos(«decided») − cos(«brush-off»); None without the model."""
    try:
        from engine import embedder
        if not embedder.available():
            return None
        v = embedder.embed([text[:1200]])[0]
        dec, brush = _centroids()
        return float(dec @ v) - float(brush @ v)
    except Exception:  # noqa: BLE001 — degrade to the lexical verdict, never fail the analysis
        return None


def assess(text: str) -> dict:
    """{substantive: bool, score, acts, boiler, concrete, sem} for one paragraph of the answer."""
    lem = set(lemmas(text))
    acts = len(lem & _ACT)
    boiler = len(_BOILER.findall(text))
    concrete = len(_CONCRETE.findall(text))
    sem = semantic(text)
    score = 0.35 * min(acts, 3) + 0.25 * min(concrete, 3) - 0.4 * min(boiler, 3) + (4.0 * sem if sem is not None else 0.0)
    # an act on the facts: a verb of action backed by something concrete (a date, a sum, a second act), not outweighed
    # by boilerplate — or a clearly «decided» meaning with no boilerplate at all
    s = sem or 0.0
    substantive = score > 0.1 and ((acts >= 1 and (concrete >= 1 or acts >= 2 or s > 0.02) and boiler <= acts)
                                   or (s > 0.06 and boiler == 0))
    return {"substantive": substantive, "score": round(score, 3), "acts": acts, "boiler": boiler, "concrete": concrete,
            "sem": None if sem is None else round(sem, 3)}


def boilerplate_only(paragraphs: list[str]) -> bool:
    """The whole answer is general norms / «к сведению» with no act on the facts anywhere."""
    return bool(paragraphs) and not any(assess(p)["substantive"] for p in paragraphs)
