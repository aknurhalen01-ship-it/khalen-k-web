package com.khalenk.kai.appk.pii

import com.khalenk.kai.appk.util.Rx
import com.khalenk.kai.appk.util.SafeRegex
import java.util.regex.Matcher
import java.util.regex.Pattern

/**
 * Локальный шреддер персональных данных — перенос серверного модуля khalen-k.com
 * (backend/pii.py, зеркало клиентского PII.clean из app.js) один к одному.
 *
 * Порядок правил важен (как на сервере):
 *  1. ФИО заявителя из поля «Ваше ФИО» (во всех падежах и с инициалами — правило из app.js);
 *  2. e-mail, коды электронных документов, даты рождения, кадастровые номера, номера обращений
 *     и исходящих писем, ИИН/БИН, телефоны;
 *  3. АДРЕСА — сначала целые цепочки через запятую, затем отдельные части адреса.
 *     Они идут раньше правил имён, чтобы улицы, названные в честь людей
 *     («проспект Ермека Серкебаева», «Абылай хана»), становились [АДРЕС_СКРЫТО], а не [ФИО_СКРЫТО];
 *  4. имена — в обычном написании и ЗАГЛАВНЫМИ.
 *
 * Двухступенчатое обезличивание, как на khalen-k.com: ступень 1 — браузер (PII.clean в app.js: «Ваше ФИО»
 * во всех формах, затем все правила), ступень 2 — сервер (pii.scrub_pii: те же правила ещё раз по уже очищенному
 * тексту). Выражения — [SafeRegex]: ленивая безопасная компиляция в переносимой форме (Rx.portable), только с
 * флагами Android, без UNICODE_CHARACTER_CLASS; буквы заданы явными диапазонами ([LETTER]), поэтому шреддер
 * работает одинаково в движке Android 12 (ICU) и в unit-тестах на JVM.
 *
 * Отличие от сервера: добавлено правило кадастровых номеров (на khalen-k.com его нет).
 */
object PiiShredder {

    // ---------------------------------------------------------------- метки (те же, что на сервере)
    const val IIN = "[ИИН_СКРЫТО]"
    const val PHONE = "[ТЕЛЕФОН_СКРЫТО]"
    const val EMAIL = "[EMAIL_СКРЫТО]"
    const val CASE_NO = "[НОМЕР_ОБРАЩЕНИЯ]"
    const val ADDR = "[АДРЕС_СКРЫТО]"
    const val FIO = "[ФИО_СКРЫТО]"
    const val DOB = "[ДАТА_РОЖДЕНИЯ_СКРЫТА]"
    const val DOC = "[КОД_ДОКУМЕНТА_СКРЫТ]"
    const val CADASTRE = "[КАДАСТРОВЫЙ_НОМЕР_СКРЫТ]"
    const val HIDDEN = "[СКРЫТО]"

    val LABELS = listOf(IIN, PHONE, EMAIL, CASE_NO, ADDR, FIO, DOB, DOC, CADASTRE, HIDDEN)

    /** Категории подсчёта замен (ключи совпадают с сервером + cadastre). */
    val CATEGORIES = listOf("iin", "phone", "email", "case", "addr", "fio", "dob", "doc", "cadastre")

    // ---------------------------------------------------------------- базовые классы символов
    private const val UP = "А-ЯЁӘҒҚҢӨҰҮҺІ"
    private const val LO = "а-яёәғқңөұүһі"
    /**
     * Буквы — явными диапазонами (латиница с диакритикой, кириллица и все буквы казахского алфавита), без \w и
     * UNICODE_CHARACTER_CLASS: одинаково в движке Android 12 (ICU) и на JVM. На сервере это [^\W\d_] Python 3.
     */
    private const val AL = "A-Za-z\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u024FА-ЯЁӘІҢҒҮҰҚӨҺа-яёәіңғүұқөһ"
    private const val LETTER = "[$AL]"
    private const val NB = """(?<![${AL}0-9]|-)"""
    private const val NA = """(?![${AL}0-9]|-)"""
    private const val S = """[ \t]"""
    private const val NW = "[$UP][$LO]+(?:-[$UP][$LO]+)?"
    private const val CW = "[$UP]{2,}(?:-[$UP]{2,})?"
    private const val INI = """[$UP]\."""

    private fun rx(src: String, ci: Boolean = false): SafeRegex = SafeRegex(src, if (ci) Rx.CI else 0)

    // ---------------------------------------------------------------- стоп-лист: слова, которые НЕ имена
    private val STOP_STEMS = linkedMapOf(
        "Республик" to 4, "Казахстан" to 3, "Қазақстан" to 4, "Министерств" to 3, "Министр" to 4,
        "Департамент" to 3, "Управлени" to 3, "Акимат" to 3, "Әкімдік" to 4, "Әкімшілі" to 4, "Комитет" to 3,
        "Прокуратур" to 3, "Прокурор" to 3, "Верховн" to 3, "Конституционн" to 3, "Специализированн" to 3,
        "Межрайонн" to 3, "Административн" to 3, "Процессуальн" to 3, "Процедурн" to 3, "Кодекс" to 3,
        "Закон" to 3, "Заң" to 4, "Постановлени" to 3, "Приказ" to 3, "Правительств" to 3, "Үкімет" to 4,
        "Парламент" to 3, "Мажилис" to 3, "Мәжіліс" to 4, "Сенат" to 3, "Президент" to 3, "Агентств" to 3,
        "Инспекци" to 3, "Отдел" to 3, "Бөлім" to 4, "Служб" to 3, "Центр" to 3, "Фонд" to 3, "Палат" to 3,
        "Совет" to 3, "Канцеляри" to 3, "Полици" to 3, "Ведомств" to 3, "Национальн" to 3, "Государственн" to 3,
        "Мемлекеттік" to 0, "Главн" to 3, "Областн" to 3, "Городск" to 3, "Районн" to 3, "Област" to 3,
        "Облыс" to 4, "Район" to 3, "Аудан" to 4, "Город" to 3, "Қала" to 4, "Уважаем" to 3, "Құрметті" to 0,
        "Заявител" to 3, "Гражданин" to 3, "Исполнител" to 3, "Ответ" to 3, "Обращени" to 3, "Жалоб" to 3,
        "Ваш" to 3, "Сіз" to 4, "Сообща" to 3, "Разъясня" to 3, "Направля" to 3, "Уведомля" to 3, "Информиру" to 3,
        "Рассмотр" to 4, "Согласно" to 0, "Настоящ" to 3, "Данн" to 3, "Приложени" to 3, "Также" to 0,
        "Однако" to 0, "Кроме" to 0, "Учитывая" to 0, "Вместе" to 0, "Ранее" to 0, "После" to 0, "Подпись" to 0,
        "Дата" to 0,
        "Директор" to 3, "Заместител" to 3, "Руководител" to 3, "Начальник" to 3, "Председател" to 3,
        "Специалист" to 3, "Басшы" to 4, "Орындаған" to 0, "Жауап" to 4, "Хат" to 3, "Өтініш" to 4, "Мекеме" to 4,
        "Басқарма" to 4, "Орган" to 3, "Доход" to 3, "Вопрос" to 3, "Ресурс" to 3, "Документ" to 3, "Работник" to 3,
        "Объект" to 3, "Акт" to 2, "Расход" to 3, "Налог" to 3, "Субъект" to 3, "Финанс" to 3, "Договор" to 3,
        "Проект" to 3, "Письм" to 3, "Жилищн" to 3, "Коммунальн" to 3, "Хозяйств" to 3, "Социальн" to 3,
        "Защит" to 3, "Қаржы" to 3, "Улиц" to 3, "Проспект" to 3, "Көше" to 3, "Даңғыл" to 3,
    )
    private val STOP_EXACT = listOf(
        "Суд(?:а|у|ом|е|ы|ов|ам|ами|ах)?", "Сот(?:ы|қа|та|тың)?", "Аким(?:а|у|ом|е)?",
        "Әкім(?:і|нің|ге|де)?", "Вам(?:и)?", "Вас", "Вы", "Иск(?:а|у|ом|е)?", "Ұлы",
        "По", "На", "Для", "При", "Как", "Если", "Что", "До", "От", "Из", "За", "Об", "Не", "Но",
        "Это", "Эти", "Этот",
    )
    private val CAPS_ONLY = listOf(
        "ГУ", "КГУ", "РГУ", "ТОО", "АО", "ИП", "РК", "ҚР", "СМАС", "АППК", "ЖКХ", "КГД",
        "МВД", "ЦОН", "НАО", "ГКП", "КГП", "РГП", "ДГД", "УГД", "ЕНПФ", "ЕАЭС",
    )
    private val CITY_STEMS = linkedMapOf(
        "Астан" to 2, "Алмат" to 2, "Шымкент" to 2, "Караганд" to 2, "Қарағанд" to 3, "Актоб" to 2,
        "Ақтөбе" to 3, "Атырау" to 3, "Тараз" to 2, "Павлодар" to 2, "Костана" to 2, "Қостанай" to 3,
        "Кызылорд" to 2, "Қызылорда" to 3, "Уральск" to 2, "Петропавловск" to 2, "Актау" to 2, "Ақтау" to 3,
        "Туркестан" to 2, "Түркістан" to 3, "Талдыкорган" to 2, "Кокшетау" to 2, "Көкшетау" to 3,
        "Экибастуз" to 2, "Жезказган" to 2, "Байконыр" to 2, "Нур-Султан" to 2, "Семе" to 1, "Орал" to 3,
    )

    private fun alt(stems: Map<String, Int>, exact: List<String> = emptyList(), letters: String = LO): String {
        val parts = exact + stems.map { (s, n) -> "${Pattern.quote(s)}[$letters]{0,$n}" }
        return "(?:" + parts.joinToString("|") + ")"
    }

    private fun upperKeys(m: Map<String, Int>): Map<String, Int> =
        LinkedHashMap<String, Int>().apply { m.forEach { (k, v) -> put(k.uppercase(), v) } }

    private val CITY = alt(CITY_STEMS)
    private val CITY_UP = alt(upperKeys(CITY_STEMS), letters = UP)
    private val STOP = alt(STOP_STEMS + CITY_STEMS, STOP_EXACT)
    private val STOP_UP = alt(upperKeys(STOP_STEMS + CITY_STEMS), STOP_EXACT.map { it.uppercase() } + CAPS_ONLY, UP)
    private val CAPS_MORPH = "[$UP]+(?:ЫХ|ИХ|ОГО|ЕГО|ОМУ|ЕМУ|СКИЙ|СКАЯ|СКОЕ|СКОЙ|СКИЕ|ЦКИЙ|НЫЙ|НАЯ|НОЕ|НОЙ|НЫЕ" +
        "|НОГО|ЦИИ|ЦИЯ|НИЯ|НИЕ|СТВА|СТВО|ОСТИ|ОСТЬ|ДІГІ|ЛІГІ|ЛЫҒЫ|ДЫҒЫ|СЫНЫҢ|СІНІҢ)"
    private val NWX = "(?!$STOP$NA)$NW"
    private val CWX = "(?!$STOP_UP$NA)$CW"
    private val CWN = "(?!(?:$STOP_UP|$CAPS_MORPH)$NA)$CW"
    private val WX = "(?:$NWX|$CWX)"

    // ---------------------------------------------------------------- отчества и формы фамилий
    private const val RU_PATR_SUF = "(?:ович|евич|ич|овна|евна|ична|инична)"
    private const val KZ_SUF = "(?:ұлы|улы|уулу|қызы|кызы|тегі|теги|келіні|келини)"
    private const val KZ_CASE = "(?:на|не|нан|нен|ның|нің|ны|ні|да|де|дан|ден|ға|ге|қа|ке|мен|бен|пен|н|ы|і)?"
    private val RU_PATR = "[$UP][$LO]+$RU_PATR_SUF[$LO]{0,3}"
    private val KZ_PATR = "(?:[$UP][$LO]+$KZ_SUF$KZ_CASE|$NW$S+$KZ_SUF$KZ_CASE)"
    private val CW_RU_PATR = "[$UP]+${RU_PATR_SUF.uppercase()}[$UP]{0,3}"
    private val CW_KZ_PATR =
        "(?:[$UP]+${KZ_SUF.uppercase()}${KZ_CASE.uppercase()}|$CW$S+${KZ_SUF.uppercase()}${KZ_CASE.uppercase()})"
    private val CW_SURNAME = "(?!$STOP_UP$NA)[$UP]+(?:ОВ|ЕВ|ЁВ|ИН|ЫН)(?:А|У|ЫМ|ОМ|Е|ОЙ|ОЮ|ЫХ)?"

    // ---------------------------------------------------------------- частые казахские имена (словарь сервера)
    private val NAMES = """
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
    """.split(' ', '\n', '\r', '\t').filter { it.isNotEmpty() }
    private const val NAME_CASE = "(?:а|я|ы|и|е|у|ю|ой|ей|ою|ом|ем|ға|ге|қа|ке|ның|нің|дың|дің|тың|тің|ны|ні|ды|ді|ты|ті" +
        "|да|де|та|те|дан|ден|тан|тен|нан|нен|мен|бен|пен|ов|ова|ев|ева|ович|овна|евич|евна" +
        "|ұлы|улы|қызы|кызы)?"
    private val NAME_STEMS = NAMES.map { if (it.last() in "ая") it.dropLast(1) else it }.distinct()
        .sortedByDescending { it.length }
    private val NAME = "(?:" + NAME_STEMS.joinToString("|") { Pattern.quote(it) } + ")" + NAME_CASE
    private val NAME_UP = "(?:" + NAME_STEMS.joinToString("|") { Pattern.quote(it.uppercase()) } + ")" + NAME_CASE.uppercase()

    /** Каждая альтернатива в нижнем регистре, С Заглавной и ЗАГЛАВНЫМИ (без \d, \t, \s внутри). */
    private fun forms(vararg alts: String): String {
        val out = ArrayList<String>()
        for (a in alts) {
            for (v in listOf(a, a.substring(0, 1).uppercase() + a.substring(1), a.uppercase())) {
                if (v !in out) out.add(v)
            }
        }
        return "(?:" + out.joinToString("|") + ")"
    }

    // ================================================================ адреса
    private val STREET_KW = forms(
        """ул\.""", "улиц(?:а|е|ы|у|ей)", """пр\.""", "пр-т", """просп\.""", "проспект(?:а|е|у|ом)?",
        """мкр\.?""", "мкр-н", "микрорайон(?:а|е|у)?", "б-р", "бульвар(?:а|е|у)?", """пер\.""",
        "переул(?:ок|ка|ке)", """наб\.""", "набережн(?:ая|ой)", "шоссе", """көш\.""", "к-сі", """даңғ\.""",
    )
    private val STREET_VALUE = """[ \t]*[$UP\d][${AL}0-9_\-]*(?:[ \t]+[$UP\d][${AL}0-9_\-]*){0,2}""" +
        """(?:[ \t]+(?:хана|батыра|би|ата|ана|бабы|ақын|акына|абыз))?"""
    private val PLACE_KW = "(?:" + listOf("""г\.""", "город", """қ\.""", """с\.""", "село", """пос\.""", "пос[её]лок", "аул")
        .joinToString("|") + "|" + forms("город", "село", "посёлок", "поселок", "аул").substring(3)
    private val KZ_STREET_POST = forms("көшесі", "даңғылы", "к-сі", """даңғ\.""", "шағын[ ]+ауданы", "мөлтек[ ]+ауданы")
    private val KZ_PLACE_POST = forms("ауданы", "облысы", "қаласы", "ауылы")
    private val BODY_AFTER = forms("әкім", "бөлім", "басқарма", "сот", "прокуратура", "департамент", "полиция", "мекеме", "мәслихат")
    private val HOUSE_KW = forms(
        """д\.""", "дом", """кв\.""", "квартира", """оф\.""", "офис", """корп\.""", "корпус", """стр\.""",
        "строение", "үй", "пәтер",
    )
    private val ANYWORD = "(?:$NW|$CW)"

    // --- целые цепочки адреса: сегменты через запятую классифицируются по одному (полное совпадение)
    private val SEG_STRONG = listOf(
        rx(
            """(?:ул|улиц[аеыу]|улицей|пр|пр-т|просп|проспект[аеу]?|мкр|мкр-н|микрорайон[аеу]?|б-р|""" +
                """бульвар[аеу]?|пер|переул(?:ок|ка|ке)|наб|набережн(?:ая|ой)|шоссе|трасса|көш|к-сі|көшесі|""" +
                """даңғ|даңғылы)(?![$AL])\.?\s*\S.{0,50}""",
            ci = true,
        ),
        rx("""(?:д|дом|кв|квартира|үй|пәтер|корп|корпус|оф|офис|стр)(?![$AL])\.?\s*№?\s*\d.{0,15}""", ci = true),
        rx("""\d{1,4}\S{0,4}\s*(?:үй|пәтер|кв|д|дом|офис)(?![$AL])\.?""", ci = true),
        rx(
            """.{1,50}?\s(?:көшесі|к-сі|даңғылы|даңғ\.|шағын\s+ауданы|мөлтек\s+ауданы|улица|проспект|""" +
                """переулок|бульвар)(?:\s+\d{1,4}\S{0,5})?""",
            ci = true,
        ),
        rx("""\d{6}(?:\s+.{1,50})?"""),
        rx("""[A-Z]\d{2}[A-Z]\d[A-Z]\d"""),
    )
    private val SEG_WEAK = listOf(
        rx("""(?:уч|участок)(?![$AL])\.?\s*№?\s*\d.{0,15}""", ci = true),
        rx("""(?:г|город|с|село|пос|п|посёлок|поселок|аул|а|қ|қала)(?![$AL])\.?\s*[$AL].{0,40}""", ci = true),
        rx(""".{1,50}?\s(?:ауданы|облысы|қаласы|ауылы|кенті|район|р-н|обл\.?|область|области|округ)""", ci = true),
        rx("""(?:республика\s+)?казахстан|қазақстан(?:\s+республикасы)?|рк|қр""", ci = true),
        rx("""№?\s*\d{1,4}\s?[$AL]?(?:\s?[/\-]\s?\d{1,4}[$AL]?)?"""),
        rx("""[$UP][$AL]*(?:-[$AL]+)?(?:\s+[$AL][$AL]*){0,2}"""),
    )
    private val TRAIL_PUNCT = rx("""[.;)\]»"']+$""")

    private enum class Kind { STRONG, WEAK }

    private fun classify(core: String): Kind? {
        if (SEG_STRONG.any { it.matcher(core).matches() }) return Kind.STRONG
        if (SEG_WEAK.any { it.matcher(core).matches() }) return Kind.WEAK
        return null
    }

    private val SEP = rx("[,;:]")

    private fun addressChains(text: String, counts: MutableMap<String, Int>): String {
        val lines = text.split("\n").toMutableList()
        for (li in lines.indices) {
            var line = lines[li]
            val segs = ArrayList<Pair<Int, Int>>()
            var start = 0
            val m = SEP.matcher(line)
            while (m.find()) {
                segs.add(start to m.start())
                start = m.end()
            }
            segs.add(start to line.length)
            data class Info(val kind: Kind?, val cs: Int, val ce: Int)
            val info = ArrayList<Info>()
            for ((a, b) in segs) {
                val seg = line.substring(a, b)
                val core = seg.trim()
                if (core.isEmpty()) {
                    info.add(Info(null, a, a))
                    continue
                }
                val cs = a + (seg.length - seg.trimStart().length)
                var kind = classify(core)
                var ce = cs + core.length
                if (kind == null) {
                    val bare = TRAIL_PUNCT.matcher(core).replaceAll("")
                    if (bare.isNotEmpty() && bare != core) {
                        kind = classify(bare)
                        ce = cs + bare.length
                    }
                }
                info.add(Info(kind, cs, ce))
            }
            val spans = ArrayList<Pair<Int, Int>>()
            var i = 0
            while (i < info.size) {
                if (info[i].kind == null) {
                    i++
                    continue
                }
                var j = i
                while (j + 1 < info.size && info[j + 1].kind != null) j++
                if ((i..j).any { info[it].kind == Kind.STRONG }) spans.add(info[i].cs to info[j].ce)
                i = j + 1
            }
            for ((a, b) in spans.asReversed()) {
                line = line.substring(0, a) + ADDR + line.substring(b)
                counts.inc("addr")
            }
            lines[li] = line
        }
        return lines.joinToString("\n")
    }

    // --- полный почтовый адрес, начинающийся с «КАЗАХСТАН,» (или с почтового индекса)
    private val ANCHOR = rx("""(?<![$AL])(?:(?:республик[аи]\s+)?(?:казахстан|қазақстан)|(?<!\d)\d{6}(?!\d))[ \t]*,""", ci = true)
    private val REGION_WORD = rx("""област|облыс|обл\.""", ci = true)
    private val DISTRICT_WORD = rx("""район|р-н|аудан""", ci = true)
    private val SHORT_LINE = rx("""[$AL][$AL]*(?:[ \t]+[$AL][$AL]*)?|\d{1,4}\S{0,4}""")
    private val ENDS_WITH_NUMBER = rx("""\d\S{0,4}$""")
    private val COMMA = rx(",")

    private fun anchoredEnd(text: String, start: Int): Int? {
        val blank = text.indexOf("\n\n", start)
        val window = text.substring(start, minOf(if (blank < 0) text.length else blank, start + 400).coerceAtLeast(start))
        val pieces = ArrayList<Pair<Int, Int>>()
        var s = 0
        val cm = COMMA.matcher(window)
        while (cm.find()) {
            pieces.add(s to cm.start())
            s = cm.end()
        }
        pieces.add(s to window.length)
        val accepted = ArrayList<Pair<Kind, String>>()
        var lastEnd: Int? = null
        for ((a, b) in pieces) {
            val raw = window.substring(a, b)
            val body = raw.trimStart()
            val off = a + raw.length - body.length
            val parts = body.split("\n")
            val starts = ArrayList<Int>().apply { add(0) }
            for (p in parts.dropLast(1)) starts.add(starts.last() + p.length + 1)
            var cur = parts[0].trim()
            var curEnd = parts[0].trimEnd().length
            var k = 1
            var stopped = false
            while (k < parts.size) {
                if (ENDS_WITH_NUMBER.matcher(cur).find() && classify(cur) != null) {
                    stopped = true
                    break
                }
                val nxt = parts[k].trim()
                if (nxt.isEmpty() || !SHORT_LINE.matcher(nxt).matches() || classify("$cur $nxt") == null) {
                    stopped = true
                    break
                }
                cur = "$cur $nxt"
                curEnd = starts[k] + parts[k].trimEnd().length
                k++
            }
            var kind = classify(cur)
            if (kind == null) {
                val bare = TRAIL_PUNCT.matcher(cur).replaceAll("")
                if (bare.isNotEmpty() && bare != cur && classify(bare) != null) {
                    kind = classify(bare)
                    curEnd -= cur.length - bare.length
                }
            }
            if (kind == null) break
            accepted.add(kind to cur)
            lastEnd = start + off + curEnd
            if (stopped) break
        }
        if (accepted.isEmpty()) return null
        val joined = accepted.joinToString(" ") { it.second }
        if (accepted.any { it.first == Kind.STRONG } ||
            (REGION_WORD.matcher(joined).find() && DISTRICT_WORD.matcher(joined).find())
        ) {
            return lastEnd
        }
        return null
    }

    private fun anchoredAddresses(text: String, counts: MutableMap<String, Int>): String {
        val out = StringBuilder()
        var pos = 0
        val m = ANCHOR.matcher(text)
        while (m.find()) {
            if (m.start() < pos) continue
            val end = anchoredEnd(text, m.end()) ?: continue
            out.append(text, pos, m.start()).append(ADDR)
            pos = end
            counts.inc("addr")
        }
        out.append(text, pos, text.length)
        return out.toString()
    }

    // --- адреса, перенесённые на несколько строк (шапка eOtinish после извлечения из PDF)
    private val ADDR_ANCHOR = rx("""(?:казахстан|қазақстан)|(?<!\d)\d{6}(?!\d)""", ci = true)
    private val LINE_CONTINUES = rx(
        """(?:,|(?<![$AL])(?:улица|ул\.|проспект|пр\.|пр-т|мкр\.?|мкр-н|микрорайон|область|обл\.|район|р-н""" +
            """|облысы|ауданы|көшесі|даңғылы|г\.|город|с\.|село|д\.|дом|кв\.|кв))\s*$""",
        ci = true,
    )
    private val ADDR_HINT = rx("""област|район|улиц|ул\.|проспект|пр\.|пр-т|ауданы|облысы|көшесі|даңғылы|мкр|микрорайон""", ci = true)

    private fun joinWrappedAddresses(text: String, counts: MutableMap<String, Int>): String {
        val lines = text.split("\n")
        val out = ArrayList<String>()
        var i = 0
        while (i < lines.size) {
            val line = lines[i]
            if (ADDR_ANCHOR.matcher(line).find() && LINE_CONTINUES.matcher(line).find()) {
                var j = i
                var joined = line
                while (j + 1 < lines.size && j - i < 6 && LINE_CONTINUES.matcher(lines[j]).find() &&
                    lines[j + 1].isNotBlank()
                ) {
                    j++
                    joined = joined.trimEnd() + " " + lines[j].trim()
                }
                if (j > i && ADDR_HINT.matcher(joined).find()) {
                    val tmp = newCounts()
                    val masked = addressChains(joined, tmp)
                    if (masked != joined) {
                        tmp.forEach { (k, v) -> counts[k] = (counts[k] ?: 0) + v }
                        out.add(masked)
                        i = j + 1
                        continue
                    }
                }
            }
            out.add(line)
            i++
        }
        return out.joinToString("\n")
    }

    // --- прочие шаблоны
    private val LAW_NUMBER = rx("""^\d+-[IVXLC]+""", ci = true)
    private val NUM_EXCEPT_BEFORE = rx(
        """(?<![$AL])(?:поликлиник|больниц|школ|лице[йяюе]|гимнази|участ(?:ок|ка|ку|ке|ком)|дом|квартир|кабинет""" +
            """|стать|пункт|приказ|постановлени|закон)[$AL]*\s*$""",
        ci = true,
    )
    private val NUMBER_SIGN = rx(
        """(?:(?:вх|исх|рег)\.?\s*)?№\s*([${AL}0-9][${AL}0-9_\-/.]*)""" +
            """(?:\s+от\s+\d{1,2}[./]\d{1,2}[./]\d{2,4}(?:\s*(?:г\.|года))?)?""",
    )
    private val REGION = rx("""$NB[$UP][$LO]+(?:ская|ский|ской|ского|скую)[ \t]+(?:обл\.|(?:област[ьиюей]|р-н|район[аеуом]?)$NA)""")
    private val BODY_BEFORE = rx(
        """(?:аким|әкім|аппарат|управлени|департамент|отдел|суд|прокурат|полици|комитет|инспекц|""" +
            """служб|центр|ГУ|КГУ|РГУ|ГКП|КГП)[^\n.;]{0,25}$""",
        ci = true,
    )

    private const val ROLE_TAIL = "(?:директора|руководителя|начальника|акима|председателя|министра)"
    private val KEY = "(?:[Зз]аявител$LETTER*|ЗАЯВИТЕЛ$LETTER*|[Гг]ражданин$LETTER*|ГРАЖДАНИН$LETTER*|[Гг]р\\.|ГР\\." +
        "|азамат(?:тың|қа|ты|та)?|[Өө]тініш$S+беруші$LETTER*|ӨТІНІШ$S+БЕРУШІ$LETTER*" +
        "|[Ии]сполнител$LETTER*|ИСПОЛНИТЕЛ$LETTER*|[Ии]сп\\.|ИСП\\.|Ф\\.?И\\.?О\\.?|[Тт]егі|ТЕГІ" +
        "|[Зз]аместитель(?:$S+$ROLE_TAIL)?|ЗАМЕСТИТЕЛЬ(?:$S+${ROLE_TAIL.uppercase()})?" +
        "|[Рр]уководител$LETTER*|РУКОВОДИТЕЛ$LETTER*|[Дд]иректор|ДИРЕКТОР|[Нн]ачальник|НАЧАЛЬНИК" +
        "|[Пп]редседател$LETTER*|ПРЕДСЕДАТЕЛ$LETTER*|[Оо]рындаған|ОРЫНДАҒАН|[Бб]асшы$LETTER*|БАСШЫ$LETTER*)"
    private const val KEY_SEP = """[ \t]*:?[ \t]*(?:\n[ \t]*)?"""
    private val KEY_VALUE = "(?:$WX(?:$S+$WX){0,2}(?:$S+$INI$S?(?:$INI)?)?|$INI$S?(?:$INI$S?)?$WX)"

    private const val DOB_DATE = """(?:\d{1,2}[./]\d{1,2}[./])?(?:19|20)\d{2}"""

    /** Одно правило: шаблон, категория, замена. [keepGroup1] — сохранить группу 1 перед меткой. */
    private class Rule(val key: String, val pattern: SafeRegex?, val label: String?, val keepGroup1: Boolean = false)

    private val RULES: List<Rule> = listOf(
        // (?<!…) — начало только с начала слова: те же совпадения, но линейно (без неё длинное слово
        // без «@» перебиралось с каждой позиции — 100 000 символов очищались десятки минут)
        Rule("email", rx("""(?<![${AL}0-9_.+-])[${AL}0-9_.+-]+@[${AL}0-9_-]+(?:\.[${AL}0-9_-]+)+"""), EMAIL),
        // коды электронных документов: 15+ латинских заглавных/цифр, хотя бы одна цифра
        Rule("doc", rx("""(?<![A-Za-z0-9])(?=[A-Z0-9]*\d)[A-Z0-9]{15,}(?![A-Za-z0-9])"""), DOC),
        // даты рождения
        Rule(
            "dob",
            rx("""(?<![\d.])$DOB_DATE(?=\s*(?:год[а-я]*\s+рождения|г\.\s*р\.|г\.\s*рождения|жылы\s+туған|ж\.\s*т\.))""", ci = true),
            DOB,
        ),
        Rule("dob", rx("""((?:дата|даты|датой)\s+рождения\s*:?\s*|туған\s+(?:күні|жылы)\s*:?\s*)$DOB_DATE(?![\d.])""", ci = true), DOB, true),
        // номера лицензий нотариусов и записей реестра
        Rule("doc", rx("""((?:лицензи$LETTER*|реестр$LETTER*(?:$S+за)?|тізілім$LETTER*)\s*)№\s*[${AL}0-9_\-/]+""", ci = true), HIDDEN, true),
        // кадастровые номера (дополнение K-Ai: на сервере правила нет): 20:311:008:123, 20-311-008-123
        Rule("cadastre", rx("""((?:кадастров$LETTER*|кадастрлық)(?:$S+(?:номер$LETTER*|нөмір$LETTER*))?\s*:?\s*(?:№\s*)?)\d[\d:\-./ ]{6,}\d""", ci = true), CADASTRE, true),
        Rule("cadastre", rx("""(?<![\d:\-])\d{2}[\:\-]\d{3}[\:\-]\d{3}[\:\-]\d{1,4}(?:[\:\-/]\d{1,4})*(?![\d:])"""), CADASTRE),
        Rule("case", rx("""$NB[$UP${"A-Z"}]{2,3}-\d{4,}(?:[-/.]\d+)*$NA"""), CASE_NO),
        Rule("number_sign", null, null),
        Rule("iin", rx("""(?<!\d)\d{12}(?!\d)"""), IIN),
        Rule("phone", rx("""(?<![\d+])(?:\+\s?7|8)(?:[\s\-()]*\d){10}(?!\d)"""), PHONE),
        Rule(
            "phone",
            rx("""((?:[Тт]ел(?:ефон|\.)?|ТЕЛ(?:ЕФОН|\.)?|[Мм]об(?:ильный|\.)?|[Фф]акс|WhatsApp|[Вв]атсап)\s*[:.]?\s*)(?=[\d+(])[\d \-()+]{5,}\d"""),
            PHONE,
            true,
        ),
        Rule("iin", rx("""(?<!\d)\d(?:[  \-]?\d){11}(?!\d)"""), IIN),
        // ---- адреса (раньше имён!)
        Rule("anchored", null, null),
        Rule("wrapped", null, null),
        Rule("chains", null, null),
        Rule("addr", rx("$NB$STREET_KW$STREET_VALUE"), ADDR),
        Rule("addr", rx("""$NB$PLACE_KW[ \t]*(?!(?:$CITY|$CITY_UP)$NA)[$UP][${AL}0-9_\-]*(?:[ \t]+[$UP][${AL}0-9_\-]*)?"""), ADDR),
        Rule("addr", rx("""$NB(?:$ANYWORD$S+){0,2}$ANYWORD$S+$KZ_STREET_POST(?:,?$S*\d+$LETTER?)?"""), ADDR),
        Rule("addr", rx("$NB(?!(?:$CITY|$CITY_UP)$NA)$ANYWORD$S+$KZ_PLACE_POST$NA(?!$S+$BODY_AFTER)"), ADDR),
        Rule("addr", rx("""$NB$HOUSE_KW[ \t]*№?[ \t]*\d+$LETTER?(?:[/\-]\d+$LETTER?)?"""), ADDR),
        Rule("region", null, null),
        // ---- имена: от самых точных к общим; обычное написание и ЗАГЛАВНЫЕ
        Rule("fio", rx("($NB$KEY$KEY_SEP)$KEY_VALUE"), FIO, true),
        Rule("fio", rx("$NB(?:$WX$S+){0,2}$KZ_PATR(?:$S+$WX)?$NA"), FIO),
        Rule("fio", rx("$NB(?:$WX$S+){0,2}$CW_KZ_PATR(?:$S+$WX)?$NA"), FIO),
        Rule("fio", rx("$NB(?:$WX$S+){0,2}$RU_PATR(?:$S+$WX)?$NA"), FIO),
        Rule("fio", rx("$NB(?:$WX$S+){0,2}$CW_RU_PATR(?:$S+$WX)?$NA"), FIO),
        Rule("fio", rx("$NB$WX$S+$INI(?:$S?$INI)?"), FIO),
        Rule("fio", rx("$NB$INI$S?(?:$INI$S?)?$WX$NA"), FIO),
        Rule("fio", rx("$NB(?:$NAME$S+$NWX|$NWX$S+$NAME)(?:$S+$NWX)?$NA"), FIO),
        Rule("fio", rx("$NB(?:$NAME_UP$S+$CWX|$CWX$S+$NAME_UP)(?:$S+$CWX)?$NA"), FIO),
        Rule("fio", rx("$NB(?:(?:$CWN$S+)?$CW_SURNAME(?:$S+$CWN){1,2}|$CWN$S+$CW_SURNAME(?:$S+$CWN)?)$NA"), FIO),
        Rule("fio", rx("$NB$NWX(?:$S+$NWX){1,2}$NA"), FIO),
        Rule("fio", rx("$NB$NAME$NA"), FIO),
        Rule("fio", rx("$NB$NAME_UP$NA"), FIO),
    )

    // Соседние метки сливаются: «[АДРЕС], [АДРЕС]» -> одна; номера дома/квартиры после улицы поглощаются.
    // v1.0.6: раньше это были выражения с повтором группы «(?:…)+» — на длинной вставке (тысячи меток подряд)
    // рекурсивный перебор переполнял стек. Теперь — линейный проход без повторяемых групп в выражениях.
    private val COLLAPSE_LABELS = listOf(ADDR, FIO)
    // Дополнение приложения (на сайте нет): казахский порядок «…, 15 пәтер» / «24 үй» после адреса тоже поглощается
    private val ADDR_NUMBER = rx(
        """[ \t]*,[ \t]*\d{1,4}$LETTER?(?:[/\-]\d{1,4})?(?:[ \t]*(?:үй|пәтер|кв|д|дом|офис)(?![$AL])\.?)?""" +
            """(?=[ \t]*(?:[,.;)\n]|$))""",
        ci = true,
    )

    /** «[МЕТКА], [МЕТКА] [МЕТКА]» -> «[МЕТКА]» (разделители — пробелы, табуляции, запятые). */
    private fun collapseLabels(text: String, label: String): String {
        if (!text.contains(label)) return text
        val out = StringBuilder(text.length)
        var pos = 0
        while (true) {
            val i = text.indexOf(label, pos)
            if (i < 0) {
                out.append(text, pos, text.length)
                return out.toString()
            }
            out.append(text, pos, i).append(label)
            var end = i + label.length
            while (true) {
                var j = end
                while (j < text.length && (text[j] == ' ' || text[j] == '\t' || text[j] == ',')) j++
                if (j > end && text.startsWith(label, j)) end = j + label.length else break
            }
            pos = end
        }
    }

    /** «[АДРЕС], 12, 5» -> «[АДРЕС]»: номера дома/квартиры сразу после адреса поглощаются. */
    private fun absorbAddressNumbers(text: String): String {
        if (!text.contains(ADDR)) return text
        val m = ADDR_NUMBER.matcher(text)
        val out = StringBuilder(text.length)
        var pos = 0
        while (true) {
            val i = text.indexOf(ADDR, pos)
            if (i < 0) {
                out.append(text, pos, text.length)
                return out.toString()
            }
            out.append(text, pos, i).append(ADDR)
            var end = i + ADDR.length
            while (end < text.length) {
                m.region(end, text.length).useTransparentBounds(true)
                if (!m.lookingAt() || m.end() == end) break
                end = m.end()
            }
            pos = end
        }
    }

    /** Все постоянные выражения шреддера (для проверки компиляции в тестах и при старте). */
    internal fun allPatterns(): List<SafeRegex> =
        SEG_STRONG + SEG_WEAK + RULES.mapNotNull { it.pattern } + listOf(
            TRAIL_PUNCT, SEP, ANCHOR, REGION_WORD, DISTRICT_WORD, SHORT_LINE, ENDS_WITH_NUMBER, COMMA, ADDR_ANCHOR,
            LINE_CONTINUES, ADDR_HINT, LAW_NUMBER, NUM_EXCEPT_BEFORE, NUMBER_SIGN, REGION, BODY_BEFORE, ADDR_NUMBER,
        ) + ownNameRules("Тестов Тест Тестович") + listOf(WHITESPACE, NOT_NAME_CHAR)

    /** Результат очистки: текст и число замен по категориям. */
    data class Result(val text: String, val counts: Map<String, Int>) {
        val total: Int get() = counts.values.sum()
    }

    private fun newCounts(): MutableMap<String, Int> = CATEGORIES.associateWith { 0 }.toMutableMap()
    private fun MutableMap<String, Int>.inc(key: String) { this[key] = (this[key] ?: 0) + 1 }

    private inline fun replace(pattern: SafeRegex, text: String, transform: (Matcher) -> String): String {
        val m = pattern.matcher(text)
        if (!m.find()) return text
        val sb = StringBuffer()
        do {
            m.appendReplacement(sb, Matcher.quoteReplacement(transform(m)))
        } while (m.find())
        m.appendTail(sb)
        return sb.toString()
    }

    /**
     * Правила для ФИО самого заявителя (поле «Ваше ФИО», перенос из app.js): каждое слово от 3 букв
     * с отрезанным окончанием (последние 1–3 буквы) в любой форме без учёта регистра, плюс все
     * варианты с инициалами: Фамилия И.О. · Фамилия И. · И.О. Фамилия · И. Фамилия.
     * Совпадение засчитывается, только если начинается с заглавной буквы — обычные слова с той же
     * основой («серия», «динамика») остаются.
     */
    internal fun ownNameRules(fullName: String?): List<SafeRegex> {
        val words = WHITESPACE.pattern.split((fullName ?: "").trim()).toList()
            .map { w -> NOT_NAME_CHAR.matcher(w).replaceAll("") }
            .filter { it.length >= 3 }
        if (words.isEmpty()) return emptyList()
        fun stem(w: String) = w.substring(0, w.length - (if (w.length >= 8) 3 else if (w.length >= 5) 2 else if (w.length == 4) 1 else 0))
        fun word(w: String) = "${Pattern.quote(stem(w))}\\p{L}{0,6}"
        fun ini(w: String) = "${Pattern.quote(w.substring(0, 1).uppercase())}\\."
        val sur = words[0]
        val name = words.getOrNull(1)
        val patr = words.getOrNull(2)
        val out = ArrayList<String>()
        if (name != null) {
            val io = if (patr != null) "${ini(name)}$S?(?:${ini(patr)})?" else ini(name)
            out.add("${word(sur)}$S+$io")
            out.add("$io$S?${word(sur)}")
        }
        for (w in words) out.add(word(w))
        return out.map { rx("$NB(?:$it)$NA", ci = true) }
    }

    private val WHITESPACE = rx("""\s+""")
    private val NOT_NAME_CHAR = rx("""[^\p{L}\-]""")

    /**
     * Полная очистка текста; [ownName] — ФИО заявителя (только в памяти, никуда не сохраняется).
     * Ступень 1 — как PII.clean в браузере khalen-k.com: «Ваше ФИО», затем все правила.
     * Ступень 2 — как pii.scrub_pii на сервере khalen-k.com: все правила ещё раз по результату ступени 1.
     */
    fun clean(input: String?, ownName: String? = null): Result {
        val counts = newCounts()
        var text = input ?: ""
        text = stage(ownNameStage(text, ownName, counts), counts)
        text = stage(text, counts)
        return Result(text, counts)
    }

    private fun ownNameStage(input: String, ownName: String?, counts: MutableMap<String, Int>): String {
        var text = input
        for (p in ownNameRules(ownName)) {
            text = replace(p, text) { m ->
                val first = m.group()[0]
                if (!Character.isUpperCase(first)) {
                    m.group()
                } else {
                    counts.inc("fio")
                    FIO
                }
            }
        }
        return text
    }

    /** Все правила шреддера по порядку (одна ступень), затем слияние соседних меток. */
    private fun stage(input: String, counts: MutableMap<String, Int>): String {
        var text = input
        for (rule in RULES) {
            text = when (rule.key) {
                "number_sign" -> {
                    val source = text
                    replace(NUMBER_SIGN, source) { m ->
                        val exceptBefore = NUM_EXCEPT_BEFORE.matcher(source)
                            .region(maxOf(0, m.start() - 40), m.start())
                            .useTransparentBounds(true)
                            .useAnchoringBounds(true)
                            .find()
                        if (LAW_NUMBER.matcher(m.group(1)).find() || exceptBefore) {
                            m.group()
                        } else {
                            counts.inc("case")
                            CASE_NO
                        }
                    }
                }
                "anchored" -> anchoredAddresses(text, counts)
                "wrapped" -> joinWrappedAddresses(text, counts)
                "chains" -> addressChains(text, counts)
                "region" -> {
                    val source = text
                    replace(REGION, source) { m ->
                        val bodyBefore = BODY_BEFORE.matcher(source)
                            .region(maxOf(0, m.start() - 80), m.start())
                            .useTransparentBounds(true)
                            .useAnchoringBounds(true)
                            .find()
                        if (bodyBefore) {
                            m.group()
                        } else {
                            counts.inc("addr")
                            ADDR
                        }
                    }
                }
                else -> replace(rule.pattern!!, text) { m ->
                    counts.inc(rule.key)
                    if (rule.keepGroup1) m.group(1) + rule.label else rule.label!!
                }
            }
        }
        repeat(2) {
            text = absorbAddressNumbers(text)
            for (lbl in COLLAPSE_LABELS) text = collapseLabels(text, lbl)
        }
        return text
    }
}
