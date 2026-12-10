"""Server-side PII shredder — the second line of defence after the browser.

Mirrors the PII module in web/app.js; both are checked against pii_cases.json.
Order matters:
  1. e-mail, case numbers, IIN, phones;
  2. ADDRESSES — whole comma-separated address chains first, then single address parts.
     They run before the name rules so that streets named after people
     («проспект Ермека Серкебаева», «Абылай хана») become [АДРЕС_СКРЫТО], not [ФИО_СКРЫТО];
  3. names — Title Case and ALL CAPS.
"""
import re

UP = "А-ЯЁӘҒҚҢӨҰҮҺІ"                       # Cyrillic capitals incl. Kazakh letters
LO = "а-яёәғқңөұүһі"                       # Cyrillic lower case incl. Kazakh letters
LETTER = r"[^\W\d_]"                     # any Unicode letter
NB = r"(?<![^\W_]|-)"                    # not preceded by a letter/digit/hyphen
NA = r"(?![^\W_]|-)"                     # not followed by a letter/digit/hyphen
S = r"[ \t]"                             # same-line whitespace (names never span lines)
NW = f"[{UP}][{LO}]+(?:-[{UP}][{LO}]+)?"  # Title Case word, incl. double «Қасым-Жомарт»
CW = f"[{UP}]{{2,}}(?:-[{UP}]{{2,}})?"     # ALL CAPS word
INI = f"[{UP}]\\."                        # one initial «Е.»

# ---- stop-list: words that are NOT names (bodies, laws, places, positions, letter phrases)
# stem -> how many extra letters (case endings) are allowed. Used for Title Case and, upper-cased, for CAPS.
STOP_STEMS = {
    "Республик": 4, "Казахстан": 3, "Қазақстан": 4, "Министерств": 3, "Министр": 4,
    "Департамент": 3, "Управлени": 3, "Акимат": 3, "Әкімдік": 4, "Әкімшілі": 4, "Комитет": 3,
    "Прокуратур": 3, "Прокурор": 3, "Верховн": 3, "Конституционн": 3, "Специализированн": 3,
    "Межрайонн": 3, "Административн": 3, "Процессуальн": 3, "Процедурн": 3, "Кодекс": 3,
    "Закон": 3, "Заң": 4, "Постановлени": 3, "Приказ": 3, "Правительств": 3, "Үкімет": 4,
    "Парламент": 3, "Мажилис": 3, "Мәжіліс": 4, "Сенат": 3, "Президент": 3, "Агентств": 3,
    "Инспекци": 3, "Отдел": 3, "Бөлім": 4, "Служб": 3, "Центр": 3, "Фонд": 3, "Палат": 3,
    "Совет": 3, "Канцеляри": 3, "Полици": 3, "Ведомств": 3, "Национальн": 3, "Государственн": 3,
    "Мемлекеттік": 0, "Главн": 3, "Областн": 3, "Городск": 3, "Районн": 3, "Област": 3,
    "Облыс": 4, "Район": 3, "Аудан": 4, "Город": 3, "Қала": 4, "Уважаем": 3, "Құрметті": 0,
    "Заявител": 3, "Гражданин": 3, "Исполнител": 3, "Ответ": 3, "Обращени": 3, "Жалоб": 3,
    "Ваш": 3, "Сіз": 4, "Сообща": 3, "Разъясня": 3, "Направля": 3, "Уведомля": 3, "Информиру": 3,
    "Рассмотр": 4, "Согласно": 0, "Настоящ": 3, "Данн": 3, "Приложени": 3, "Также": 0,
    "Однако": 0, "Кроме": 0, "Учитывая": 0, "Вместе": 0, "Ранее": 0, "После": 0, "Подпись": 0,
    "Дата": 0,
    # positions and words typical of official headers (mostly seen in CAPS)
    "Директор": 3, "Заместител": 3, "Руководител": 3, "Начальник": 3, "Председател": 3,
    "Специалист": 3, "Басшы": 4, "Орындаған": 0, "Жауап": 4, "Хат": 3, "Өтініш": 4, "Мекеме": 4,
    "Басқарма": 4, "Орган": 3, "Доход": 3, "Вопрос": 3, "Ресурс": 3, "Документ": 3, "Работник": 3,
    "Объект": 3, "Акт": 2, "Расход": 3, "Налог": 3, "Субъект": 3, "Финанс": 3, "Договор": 3,
    "Проект": 3, "Письм": 3, "Жилищн": 3, "Коммунальн": 3, "Хозяйств": 3, "Социальн": 3,
    "Защит": 3, "Қаржы": 3, "Улиц": 3, "Проспект": 3, "Көше": 3, "Даңғыл": 3,
}
STOP_EXACT = [
    "Суд(?:а|у|ом|е|ы|ов|ам|ами|ах)?", "Сот(?:ы|қа|та|тың)?", "Аким(?:а|у|ом|е)?",
    "Әкім(?:і|нің|ге|де)?", "Вам(?:и)?", "Вас", "Вы", "Иск(?:а|у|ом|е)?", "Ұлы",
    "По", "На", "Для", "При", "Как", "Если", "Что", "До", "От", "Из", "За", "Об", "Не", "Но",
    "Это", "Эти", "Этот",
]
# abbreviations only ever written in caps
CAPS_ONLY = ["ГУ", "КГУ", "РГУ", "ТОО", "АО", "ИП", "РК", "ҚР", "СМАС", "АППК", "ЖКХ", "КГД",
             "МВД", "ЦОН", "НАО", "ГКП", "КГП", "РГП", "ДГД", "УГД", "ЕНПФ", "ЕАЭС"]
# Cities: kept in names of bodies («по г. Алматы») and never treated as a surname.
CITY_STEMS = {
    "Астан": 2, "Алмат": 2, "Шымкент": 2, "Караганд": 2, "Қарағанд": 3, "Актоб": 2,
    "Ақтөбе": 3, "Атырау": 3, "Тараз": 2, "Павлодар": 2, "Костана": 2, "Қостанай": 3,
    "Кызылорд": 2, "Қызылорда": 3, "Уральск": 2, "Петропавловск": 2, "Актау": 2, "Ақтау": 3,
    "Туркестан": 2, "Түркістан": 3, "Талдыкорган": 2, "Кокшетау": 2, "Көкшетау": 3,
    "Экибастуз": 2, "Жезказган": 2, "Байконыр": 2, "Нур-Султан": 2, "Семе": 1, "Орал": 3,
}


def _alt(stems: dict, exact=(), letters=LO) -> str:
    parts = list(exact) + [f"{re.escape(s)}[{letters}]{{0,{n}}}" for s, n in stems.items()]
    return "(?:" + "|".join(parts) + ")"


CITY = _alt(CITY_STEMS)
CITY_UP = _alt({s.upper(): n for s, n in CITY_STEMS.items()}, letters=UP)
STOP = _alt({**STOP_STEMS, **CITY_STEMS}, STOP_EXACT)
STOP_UP = _alt({s.upper(): n for s, n in {**STOP_STEMS, **CITY_STEMS}.items()},
               [e.upper() for e in STOP_EXACT] + CAPS_ONLY, letters=UP)
# CAPS words with adjective/abstract-noun endings — typical of body names, never a name neighbour
CAPS_MORPH = (f"[{UP}]+(?:ЫХ|ИХ|ОГО|ЕГО|ОМУ|ЕМУ|СКИЙ|СКАЯ|СКОЕ|СКОЙ|СКИЕ|ЦКИЙ|НЫЙ|НАЯ|НОЕ|НОЙ|НЫЕ"
              f"|НОГО|ЦИИ|ЦИЯ|НИЯ|НИЕ|СТВА|СТВО|ОСТИ|ОСТЬ|ДІГІ|ЛІГІ|ЛЫҒЫ|ДЫҒЫ|СЫНЫҢ|СІНІҢ)")
NWX = f"(?!{STOP}{NA}){NW}"              # Title Case word that is not on the stop-list
CWX = f"(?!{STOP_UP}{NA}){CW}"           # CAPS word that is not on the stop-list
CWN = f"(?!(?:{STOP_UP}|{CAPS_MORPH}){NA}){CW}"  # ... and not adjective-shaped
WX = f"(?:{NWX}|{CWX})"                  # name-shaped word in either case

# ---- patronymics and surname shapes
RU_PATR_SUF = "(?:ович|евич|ич|овна|евна|ична|инична)"
KZ_SUF = "(?:ұлы|улы|уулу|қызы|кызы|тегі|теги|келіні|келини)"
KZ_CASE = "(?:на|не|нан|нен|ның|нің|ны|ні|да|де|дан|ден|ға|ге|қа|ке|мен|бен|пен|н|ы|і)?"
RU_PATR = f"[{UP}][{LO}]+{RU_PATR_SUF}[{LO}]{{0,3}}"
KZ_PATR = f"(?:[{UP}][{LO}]+{KZ_SUF}{KZ_CASE}|{NW}{S}+{KZ_SUF}{KZ_CASE})"
CW_RU_PATR = f"[{UP}]+{RU_PATR_SUF.upper()}[{UP}]{{0,3}}"
CW_KZ_PATR = f"(?:[{UP}]+{KZ_SUF.upper()}{KZ_CASE.upper()}|{CW}{S}+{KZ_SUF.upper()}{KZ_CASE.upper()})"
CW_SURNAME = f"(?!{STOP_UP}{NA})[{UP}]+(?:ОВ|ЕВ|ЁВ|ИН|ЫН)(?:А|У|ЫМ|ОМ|Е|ОЙ|ОЮ|ЫХ)?"

# ---- common Kazakh first names (Kazakh + Russian spelling); case endings are added below
NAMES = """
Ерлан Нұрлан Нурлан Айдос Арман Бауыржан Данияр Қайрат Кайрат Серік Серик Марат Болат Талғат
Талгат Азамат Руслан Дархан Асқар Аскар Ерболат Ержан Ерік Ерик Бекзат Нұрсұлтан Нурсултан
Әлихан Алихан Ақылбек Акылбек Бақытжан Бахытжан Ғалым Галым Жандос Мұрат Мурат Нұржан Нуржан
Олжас Санжар Темірлан Тимур Мирас Әділет Адилет Ерасыл Ернар Жасұлан Жасулан Қанат Канат Мейрам
Мұхтар Мухтар Нұрбол Нурбол Рустам Сабит Самат Сұлтан Султан Тоқтар Токтар Ұлан Улан Шыңғыс
Чингиз Айбек Айдар Алмас Амир Арсен Асхат Бағдат Багдат Бекболат Берік Берик Дәулет Даулет
Димаш Ербол Жанболат Жомарт Қуаныш Куаныш Мақсат Максат Нұрлыбек Нурлыбек Рахат Ринат Сәкен
Сакен Әсет Асет Ілияс Ильяс Айбол Ғабит Габит Ерназар Нұрдәулет Әбдіхалық Сапар
Айгүл Айгуль Динара Әсел Асель Гүлнар Гульнар Мәдина Мадина Жанар Салтанат Қарлығаш Карлыгаш
Аружан Айжан Айгерім Айгерим Ақбота Акбота Әйгерім Гүлмира Гульмира Жанна Жұлдыз Жулдыз Зарина
Әлия Алия Аида Айнұр Айнур Балжан Гаухар Гауһар Дильназ Жансая Камила Ләззат Ляззат Мейрамгүл
Назерке Нұргүл Нургуль Перизат Сауле Сәуле Томирис Ұлжан Улжан Ақмарал Акмарал Айым Бибігүл
Бибигуль Дариға Дарига Индира Кәмшат Камшат Меруерт Сабина Толқын Толкын Шынар Әлима Алима
Гүлжан Гульжан Райхан Сандуғаш Сандугаш Асем Әсем Айсұлу Айсулу Мөлдір Молдир Нұрай Нурай
""".split()
NAME_CASE = ("(?:а|я|ы|и|е|у|ю|ой|ей|ою|ом|ем|ға|ге|қа|ке|ның|нің|дың|дің|тың|тің|ны|ні|ды|ді|ты|ті"
             "|да|де|та|те|дан|ден|тан|тен|нан|нен|мен|бен|пен|ов|ова|ев|ева|ович|овна|евич|евна"
             "|ұлы|улы|қызы|кызы)?")
_name_stems = sorted({n[:-1] if n[-1] in "ая" else n for n in NAMES}, key=len, reverse=True)
NAME = "(?:" + "|".join(map(re.escape, _name_stems)) + ")" + NAME_CASE
NAME_UP = "(?:" + "|".join(re.escape(s.upper()) for s in _name_stems) + ")" + NAME_CASE.upper()

# ---- labels
IIN = "[ИИН_СКРЫТО]"
PHONE = "[ТЕЛЕФОН_СКРЫТО]"
EMAIL = "[EMAIL_СКРЫТО]"
CASE_NO = "[НОМЕР_ОБРАЩЕНИЯ]"
ADDR = "[АДРЕС_СКРЫТО]"
FIO = "[ФИО_СКРЫТО]"
DOB = "[ДАТА_РОЖДЕНИЯ_СКРЫТА]"
DOC = "[КОД_ДОКУМЕНТА_СКРЫТ]"
HIDDEN = "[СКРЫТО]"


def _forms(*alts: str) -> str:
    """Each alternative in lower case, Capitalised and UPPER CASE.
    Alternatives must not contain escapes like \\d, \\t, \\s (upper() would turn them into \\D, \\T, \\S)."""
    out = []
    for a in alts:
        for v in (a, a[0].upper() + a[1:], a.upper()):
            if v not in out:
                out.append(v)
    return "(?:" + "|".join(out) + ")"


# =============================================================== addresses
STREET_KW = _forms(r"ул\.", "улиц(?:а|е|ы|у|ей)", r"пр\.", "пр-т", r"просп\.", "проспект(?:а|е|у|ом)?",
                   r"мкр\.?", "мкр-н", "микрорайон(?:а|е|у)?", "б-р", "бульвар(?:а|е|у)?", r"пер\.",
                   "переул(?:ок|ка|ке)", r"наб\.", "набережн(?:ая|ой)", "шоссе", r"көш\.", "к-сі", r"даңғ\.")
STREET_VALUE = (rf"[ \t]*[{UP}\d][\w\-]*(?:[ \t]+[{UP}\d][\w\-]*){{0,2}}"
                rf"(?:[ \t]+(?:хана|батыра|би|ата|ана|бабы|ақын|акына|абыз))?")
PLACE_KW = "(?:" + "|".join([r"г\.", "город", r"қ\.", r"с\.", "село", r"пос\.", "пос[её]лок", "аул"]) + "|" + \
    _forms("город", "село", "посёлок", "поселок", "аул")[3:]
KZ_STREET_POST = _forms("көшесі", "даңғылы", "к-сі", r"даңғ\.", "шағын[ ]+ауданы", "мөлтек[ ]+ауданы")
KZ_PLACE_POST = _forms("ауданы", "облысы", "қаласы", "ауылы")
BODY_AFTER = _forms("әкім", "бөлім", "басқарма", "сот", "прокуратура", "департамент", "полиция", "мекеме",
                    "мәслихат")
# (land plots «участок № 5» are deliberately not here: on their own they are kept)
HOUSE_KW = _forms(r"д\.", "дом", r"кв\.", "квартира", r"оф\.", "офис", r"корп\.", "корпус", r"стр\.",
                  "строение", "үй", "пәтер")
ANYWORD = f"(?:{NW}|{CW})"

# --- whole address chains: comma-separated segments classified one by one (full match)
_I = re.I
_SEG_STRONG = [
    re.compile(r"(?:ул|улиц[аеыу]|улицей|пр|пр-т|просп|проспект[аеу]?|мкр|мкр-н|микрорайон[аеу]?|б-р|"
               r"бульвар[аеу]?|пер|переул(?:ок|ка|ке)|наб|набережн(?:ая|ой)|шоссе|трасса|көш|к-сі|көшесі|"
               r"даңғ|даңғылы)(?![^\W\d_])\.?\s*\S.{0,50}", _I),
    re.compile(r"(?:д|дом|кв|квартира|үй|пәтер|корп|корпус|оф|офис|стр)(?![^\W\d_])\.?\s*№?\s*\d.{0,15}", _I),
    re.compile(r"\d{1,4}\S{0,4}\s*(?:үй|пәтер|кв|д|дом|офис)(?![^\W\d_])\.?", _I),
    re.compile(r".{1,50}?\s(?:көшесі|к-сі|даңғылы|даңғ\.|шағын\s+ауданы|мөлтек\s+ауданы|улица|проспект|"
               r"переулок|бульвар)(?:\s+\d{1,4}\S{0,5})?", _I),
    re.compile(r"\d{6}(?:\s+.{1,50})?"),                              # postal index 050000
    re.compile(r"[A-Z]\d{2}[A-Z]\d[A-Z]\d"),                          # new KZ postcode A05X9K3
]
_SEG_WEAK = [
    re.compile(r"(?:уч|участок)(?![^\W\d_])\.?\s*№?\s*\d.{0,15}", _I),    # land plot: part of a chain only
    re.compile(r"(?:г|город|с|село|пос|п|посёлок|поселок|аул|а|қ|қала)(?![^\W\d_])\.?\s*[^\W\d_].{0,40}", _I),
    re.compile(r".{1,50}?\s(?:ауданы|облысы|қаласы|ауылы|кенті|район|р-н|обл\.?|область|области|округ)", _I),
    re.compile(r"(?:республика\s+)?казахстан|қазақстан(?:\s+республикасы)?|рк|қр", _I),
    re.compile(r"№?\s*\d{1,4}\s?[^\W\d_]?(?:\s?[/\-]\s?\d{1,4}[^\W\d_]?)?"),
    re.compile(rf"[{UP}][^\W\d_]*(?:-[^\W\d_]+)?(?:\s+[^\W\d_][^\W\d_\-]*){{0,2}}"),  # «Каскелен», «Абылай хана»
]
_TRAIL_PUNCT = re.compile(r"[.;)\]»\"']+$")


def _classify(core: str):
    for rx in _SEG_STRONG:
        if rx.fullmatch(core):
            return "strong"
    for rx in _SEG_WEAK:
        if rx.fullmatch(core):
            return "weak"
    return None


def _address_chains(text: str, counts: dict) -> str:
    lines = text.split("\n")
    for li, line in enumerate(lines):
        segs, start = [], 0
        for m in re.finditer(r"[,;:]", line):
            segs.append((start, m.start()))
            start = m.end()
        segs.append((start, len(line)))
        info = []                                   # (kind, core_start, core_end)
        for a, b in segs:
            seg = line[a:b]
            core = seg.strip()
            if not core:
                info.append((None, a, a))
                continue
            cs = a + (len(seg) - len(seg.lstrip()))
            kind, ce = _classify(core), cs + len(core)
            if kind is None:
                bare = _TRAIL_PUNCT.sub("", core)
                if bare and bare != core:
                    kind, ce = _classify(bare), cs + len(bare)
            info.append((kind, cs, ce))
        spans, i = [], 0
        while i < len(info):
            if info[i][0] is None:
                i += 1
                continue
            j = i
            while j + 1 < len(info) and info[j + 1][0] is not None:
                j += 1
            if any(k == "strong" for k, _, _ in info[i:j + 1]):
                spans.append((info[i][1], info[j][2]))
            i = j + 1
        for a, b in reversed(spans):
            line = line[:a] + ADDR + line[b:]
            counts["addr"] += 1
        lines[li] = line
    return "\n".join(lines)


# --- full postal address that starts with «КАЗАХСТАН,» (or a postal index) — captured from that
# word to the house/flat number, across any line breaks pdf.js put inside it
# («… КАРАСАЙСКИЙ\nРАЙОН, …», «УЛИЦА Абылай\nхана, 158, 4»).
_ANCHOR = re.compile(r"(?<![^\W\d_])(?:(?:республик[аи]\s+)?(?:казахстан|қазақстан)|(?<!\d)\d{6}(?!\d))[ \t]*,", re.I)
_REGION_WORD = re.compile(r"област|облыс|обл\.", re.I)
_DISTRICT_WORD = re.compile(r"район|р-н|аудан", re.I)
_SHORT_LINE = re.compile(r"[^\W\d_][^\W\d_\-]*(?:[ \t]+[^\W\d_][^\W\d_\-]*)?|\d{1,4}\S{0,4}")  # ≤ 2 words or a number


def _anchored_end(text: str, start: int):
    """End offset of the address that follows the anchor at `start`, or None."""
    blank = text.find("\n\n", start)
    window = text[start:min(len(text) if blank < 0 else blank, start + 400)]
    pieces, s = [], 0
    for m in re.finditer(",", window):
        pieces.append((s, m.start()))
        s = m.end()
    pieces.append((s, len(window)))
    accepted, last_end = [], None
    for a, b in pieces:
        raw = window[a:b]
        body = raw.lstrip()
        off = a + len(raw) - len(body)
        parts = body.split("\n")
        starts = [0]
        for p in parts[:-1]:
            starts.append(starts[-1] + len(p) + 1)
        cur, cur_end, k, stopped = parts[0].strip(), len(parts[0].rstrip()), 1, False
        while k < len(parts):
            if re.search(r"\d\S{0,4}$", cur) and _classify(cur):   # «…, 4» — the address is complete
                stopped = True
                break
            nxt = parts[k].strip()
            if not nxt or not _SHORT_LINE.fullmatch(nxt) or not _classify(f"{cur} {nxt}"):
                stopped = True
                break
            cur, cur_end, k = f"{cur} {nxt}", starts[k] + len(parts[k].rstrip()), k + 1
        kind = _classify(cur)
        if kind is None:
            bare = _TRAIL_PUNCT.sub("", cur)
            if bare and bare != cur and _classify(bare):
                kind, cur_end = _classify(bare), cur_end - (len(cur) - len(bare))
        if kind is None:
            break
        accepted.append((kind, cur))
        last_end = start + off + cur_end
        if stopped:
            break
    if not accepted:
        return None
    joined = " ".join(t for _, t in accepted)
    if any(k == "strong" for k, _ in accepted) or (_REGION_WORD.search(joined) and _DISTRICT_WORD.search(joined)):
        return last_end
    return None


def _anchored_addresses(text: str, counts: dict) -> str:
    out, pos = [], 0
    for m in _ANCHOR.finditer(text):
        if m.start() < pos:
            continue
        end = _anchored_end(text, m.end())
        if end is None:
            continue
        out += [text[pos:m.start()], ADDR]
        pos = end
        counts["addr"] += 1
    out.append(text[pos:])
    return "".join(out)


# --- addresses wrapped over several lines (pdf.js output of the eOtinish header):
# «КАЗАХСТАН, АЛМАТИНСКАЯ ОБЛАСТЬ,\nКАРАСАЙСКИЙ РАЙОН, Каскелен, УЛИЦА\nАбылай хана, 158, 4».
# A line that contains «Казахстан» or a 6-digit postal index and ends with «,» or an address
# word is glued to the next lines; the result goes through the chain detector and is kept only
# if it really was an address (otherwise the original line breaks are left untouched).
_ADDR_ANCHOR = re.compile(r"(?:казахстан|қазақстан)|(?<!\d)\d{6}(?!\d)", re.I)
_LINE_CONTINUES = re.compile(
    r"(?:,|(?<![^\W\d_])(?:улица|ул\.|проспект|пр\.|пр-т|мкр\.?|мкр-н|микрорайон|область|обл\.|район|р-н"
    r"|облысы|ауданы|көшесі|даңғылы|г\.|город|с\.|село|д\.|дом|кв\.|кв))\s*$", re.I)
_ADDR_HINT = re.compile(r"област|район|улиц|ул\.|проспект|пр\.|пр-т|ауданы|облысы|көшесі|даңғылы|мкр|микрорайон", re.I)


def _join_wrapped_addresses(text: str, counts: dict) -> str:
    lines = text.split("\n")
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        if _ADDR_ANCHOR.search(line) and _LINE_CONTINUES.search(line):
            j, joined = i, line
            while (j + 1 < len(lines) and j - i < 6 and _LINE_CONTINUES.search(lines[j])
                   and lines[j + 1].strip()):
                j += 1
                joined = joined.rstrip() + " " + lines[j].strip()
            if j > i and _ADDR_HINT.search(joined):
                tmp = dict.fromkeys(counts, 0)
                masked = _address_chains(joined, tmp)
                if masked != joined:
                    for k, v in tmp.items():
                        counts[k] += v
                    out.append(masked)
                    i = j + 1
                    continue
        out.append(line)
        i += 1
    return "\n".join(out)


# --- other patterns
_LAW_NUMBER = re.compile(r"^\d+-[IVXLC]+", re.I)  # «№ 350-VI» — номер закона, не обращения
# «поликлиника № 12», «школы № 45», «участок № 5», «пункту № 3», «Приказ № 123» … are not case numbers
_NUM_EXCEPT_BEFORE = re.compile(
    r"(?<![^\W\d_])(?:поликлиник|больниц|школ|лице[йяюе]|гимнази|участ(?:ок|ка|ку|ке|ком)|дом|квартир|кабинет"
    r"|стать|пункт|приказ|постановлени|закон)[^\W\d_]*\s*$", re.I)
_NUMBER_SIGN = re.compile(
    rf"(?:(?:вх|исх|рег)\.?\s*)?№\s*([^\W_][\w\-/.]*)"
    rf"(?:\s+от\s+\d{{1,2}}[./]\d{{1,2}}[./]\d{{2,4}}(?:\s*(?:г\.|года))?)?")
# «Алматинской области», «Есильского района» — an address part, unless it belongs to the
# name of a state body written just before it («Аппарат акима Есильского района»).
_REGION = re.compile(rf"{NB}[{UP}][{LO}]+(?:ская|ский|ской|ского|скую)[ \t]+(?:обл\.|(?:област[ьиюей]|р-н|район[аеуом]?){NA})")
_BODY_BEFORE = re.compile(
    r"(?:аким|әкім|аппарат|управлени|департамент|отдел|суд|прокурат|полици|комитет|инспекц|"
    r"служб|центр|ГУ|КГУ|РГУ|ГКП|КГП)[^\n.;]{0,25}$", re.I)

ROLE_TAIL = "(?:директора|руководителя|начальника|акима|председателя|министра)"
_KEY = (rf"(?:[Зз]аявител{LETTER}*|ЗАЯВИТЕЛ{LETTER}*|[Гг]ражданин{LETTER}*|ГРАЖДАНИН{LETTER}*|[Гг]р\.|ГР\."
        rf"|азамат(?:тың|қа|ты|та)?|[Өө]тініш{S}+беруші{LETTER}*|ӨТІНІШ{S}+БЕРУШІ{LETTER}*"
        rf"|[Ии]сполнител{LETTER}*|ИСПОЛНИТЕЛ{LETTER}*|[Ии]сп\.|ИСП\.|Ф\.?И\.?О\.?|[Тт]егі|ТЕГІ"
        rf"|[Зз]аместитель(?:{S}+{ROLE_TAIL})?|ЗАМЕСТИТЕЛЬ(?:{S}+{ROLE_TAIL.upper()})?"
        rf"|[Рр]уководител{LETTER}*|РУКОВОДИТЕЛ{LETTER}*|[Дд]иректор|ДИРЕКТОР|[Нн]ачальник|НАЧАЛЬНИК"
        rf"|[Пп]редседател{LETTER}*|ПРЕДСЕДАТЕЛ{LETTER}*|[Оо]рындаған|ОРЫНДАҒАН|[Бб]асшы{LETTER}*|БАСШЫ{LETTER}*)")
_KEY_SEP = f"[ \\t]*:?[ \\t]*(?:\\n[ \\t]*)?"     # the name may follow on the next line
_KEY_VALUE = (f"(?:{WX}(?:{S}+{WX}){{0,2}}(?:{S}+{INI}{S}?(?:{INI})?)?"
              f"|{INI}{S}?(?:{INI}{S}?)?{WX})")

DOB_DATE = r"(?:\d{1,2}[./]\d{1,2}[./])?(?:19|20)\d{2}"

_RULES = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), EMAIL),
    # e-document codes: 15+ Latin capitals/digits with at least one digit (WR1506709261103174959K57178D)
    ("doc", re.compile(r"(?<![A-Za-z0-9])(?=[A-Z0-9]*\d)[A-Z0-9]{15,}(?![A-Za-z0-9])"), DOC),
    # birth dates: «30.11.1974 года рождения», «1974 г.р.», «дата рождения: …», «1974 жылы туған»
    ("dob", re.compile(rf"(?<![\d.]){DOB_DATE}(?=\s*(?:год[а-я]*\s+рождения|г\.\s*р\.|г\.\s*рождения|жылы\s+туған|ж\.\s*т\.))", re.I), DOB),
    ("dob", re.compile(rf"((?:дата|даты|датой)\s+рождения\s*:?\s*|туған\s+(?:күні|жылы)\s*:?\s*){DOB_DATE}(?![\d.])", re.I), r"\1" + DOB),
    # notary licence / registry entry numbers
    ("doc", re.compile(rf"((?:лицензи{LETTER}*|реестр{LETTER}*(?:{S}+за)?|тізілім{LETTER}*)\s*)№\s*[\w\-/]+", re.I), r"\1" + HIDDEN),
    ("case", re.compile(rf"{NB}[{UP}A-Z]{{2,3}}-\d{{4,}}(?:[-/.]\d+)*{NA}"), CASE_NO),
    ("number_sign", None, None),
    ("iin", re.compile(r"(?<!\d)\d{12}(?!\d)"), IIN),
    ("phone", re.compile(r"(?<![\d+])(?:\+\s?7|8)(?:[\s\-().]*\d){10}(?!\d)"), PHONE),
    ("phone", re.compile(r"((?:[Тт]ел(?:ефон|\.)?|ТЕЛ(?:ЕФОН|\.)?|[Мм]об(?:ильный|\.)?|[Фф]акс|WhatsApp|[Вв]атсап)\s*[:.]?\s*)"
                         r"(?=[\d+(])[\d \-()+]{5,}\d"), r"\1" + PHONE),
    # vehicle registration plates (KZ, 2012+): «123 ABC 02», «123ABC02» — Latin letters only (Cyrillic «100 ТОО 15» is not a plate)
    ("doc", re.compile(r"(?<!\w)\d{3}[ \-]?[A-Z]{2,3}[ \-]?\d{2}(?!\w)"), HIDDEN),
    ("iin", re.compile(r"(?<!\d)\d(?:[  \-]?\d){11}(?!\d)"), IIN),
    # ---- addresses (before names!)
    ("anchored", None, None),
    ("wrapped", None, None),
    ("chains", None, None),
    ("addr", re.compile(rf"{NB}{STREET_KW}{STREET_VALUE}"), ADDR),
    ("addr", re.compile(rf"{NB}{PLACE_KW}[ \t]*(?!(?:{CITY}|{CITY_UP}){NA})[{UP}][\w\-]*(?:[ \t]+[{UP}][\w\-]*)?"), ADDR),
    ("addr", re.compile(rf"{NB}(?:{ANYWORD}{S}+){{0,2}}{ANYWORD}{S}+{KZ_STREET_POST}(?:,?{S}*\d+{LETTER}?)?"), ADDR),
    ("addr", re.compile(rf"{NB}(?!(?:{CITY}|{CITY_UP}){NA}){ANYWORD}{S}+{KZ_PLACE_POST}{NA}(?!{S}+{BODY_AFTER})"), ADDR),
    ("addr", re.compile(rf"{NB}{HOUSE_KW}[ \t]*№?[ \t]*\d+{LETTER}?(?:[/\-]\d+{LETTER}?)?"), ADDR),
    ("region", None, None),
    # ---- names: most specific first; Title Case and CAPS
    ("fio", re.compile(rf"({NB}{_KEY}{_KEY_SEP}){_KEY_VALUE}"), r"\1" + FIO),
    ("fio", re.compile(rf"{NB}(?:{WX}{S}+){{0,2}}{KZ_PATR}(?:{S}+{WX})?{NA}"), FIO),
    ("fio", re.compile(rf"{NB}(?:{WX}{S}+){{0,2}}{CW_KZ_PATR}(?:{S}+{WX})?{NA}"), FIO),
    ("fio", re.compile(rf"{NB}(?:{WX}{S}+){{0,2}}{RU_PATR}(?:{S}+{WX})?{NA}"), FIO),
    ("fio", re.compile(rf"{NB}(?:{WX}{S}+){{0,2}}{CW_RU_PATR}(?:{S}+{WX})?{NA}"), FIO),
    ("fio", re.compile(rf"{NB}{WX}{S}+{INI}(?:{S}?{INI})?"), FIO),
    ("fio", re.compile(rf"{NB}{INI}{S}?(?:{INI}{S}?)?{WX}{NA}"), FIO),
    ("fio", re.compile(rf"{NB}(?:{NAME}{S}+{NWX}|{NWX}{S}+{NAME})(?:{S}+{NWX})?{NA}"), FIO),
    ("fio", re.compile(rf"{NB}(?:{NAME_UP}{S}+{CWX}|{CWX}{S}+{NAME_UP})(?:{S}+{CWX})?{NA}"), FIO),
    ("fio", re.compile(rf"{NB}(?:(?:{CWN}{S}+)?{CW_SURNAME}(?:{S}+{CWN}){{1,2}}|{CWN}{S}+{CW_SURNAME}(?:{S}+{CWN})?){NA}"), FIO),
    ("fio", re.compile(rf"{NB}{NWX}(?:{S}+{NWX}){{1,2}}{NA}"), FIO),
    ("fio", re.compile(rf"{NB}{NAME}{NA}"), FIO),
    ("fio", re.compile(rf"{NB}{NAME_UP}{NA}"), FIO),
]

# merge neighbours: «[АДРЕС], [АДРЕС]» -> one label; swallow house/flat numbers left after a street
_COLLAPSE = [(re.compile(rf"{re.escape(lbl)}(?:[ \t,]+{re.escape(lbl)})+"), lbl) for lbl in (ADDR, FIO)]
_ADDR_NUMBERS = re.compile(
    rf"{re.escape(ADDR)}(?:[ \t]*,[ \t]*\d{{1,4}}{LETTER}?(?:[/\-]\d{{1,4}})?(?=[ \t]*(?:[,.;)\n]|$)))+")


def scrub(text: str) -> tuple[str, dict]:
    counts = {"iin": 0, "phone": 0, "email": 0, "case": 0, "addr": 0, "fio": 0, "dob": 0, "doc": 0}

    def number_sign(m: re.Match) -> str:
        if _LAW_NUMBER.match(m.group(1)) or _NUM_EXCEPT_BEFORE.search(m.string, max(0, m.start() - 40), m.start()):
            return m.group(0)
        counts["case"] += 1
        return CASE_NO

    def region(m: re.Match) -> str:
        if _BODY_BEFORE.search(m.string, 0, m.start()):
            return m.group(0)
        counts["addr"] += 1
        return ADDR

    for key, rx, label in _RULES:
        if key == "number_sign":
            text = _NUMBER_SIGN.sub(number_sign, text)
        elif key == "anchored":
            text = _anchored_addresses(text, counts)
        elif key == "wrapped":
            text = _join_wrapped_addresses(text, counts)
        elif key == "chains":
            text = _address_chains(text, counts)
        elif key == "region":
            text = _REGION.sub(region, text)
        else:
            text, n = rx.subn(label, text)
            counts[key] += n
    for _ in range(2):
        text = _ADDR_NUMBERS.sub(ADDR, text)
        for rx, lbl in _COLLAPSE:
            text = rx.sub(lbl, text)
    return text, counts


def scrub_pii(text: str) -> tuple[str, int]:
    cleaned, counts = scrub(text)
    return cleaned, sum(counts.values())


# ---- basic sanitizer for author texts («Arnur»): ONLY stray IINs and phone numbers.
# The full shredder above would turn ordinary Title Case words of a long manifesto into [ФИО_СКРЫТО];
# here paragraphs, line breaks, markup (##, **, -, 1., >) and links stay exactly as written.
# Links are never touched (a long number inside a URL is not an IIN).
_URL = re.compile(r"https?://[^\s<>\"'`]+")
_BASIC = [
    (re.compile(r"(?<![\d+])(?:\+\s?7|8)(?:[ \t\-().]*\d){10}(?!\d)"), PHONE),
    (re.compile(r"(?<!\d)\d{12}(?!\d)"), IIN),
    # spaced «900 101 300 123»; not a part of a longer number or of a decimal («1 234,56» / «12.03…»)
    (re.compile(r"(?<!\d)(?<!\d[.,])\d(?:[  \-]?\d){11}(?!\d|[.,]\d)"), IIN),
]


def scrub_basic(text: str) -> tuple[str, int]:
    out, n, pos = [], 0, 0
    for m in list(_URL.finditer(text)) + [None]:
        part = text[pos:m.start()] if m else text[pos:]
        for rx, label in _BASIC:
            part, k = rx.subn(label, part)
            n += k
        out.append(part)
        if m:
            out.append(m.group(0))
            pos = m.end()
    return "".join(out), n
