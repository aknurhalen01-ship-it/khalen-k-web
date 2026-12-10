package com.khalenk.kai.appk.ai

import com.khalenk.kai.appk.pii.PiiShredder
import com.khalenk.kai.appk.util.Rx
import com.khalenk.kai.appk.util.SafeRegex
import java.net.URI
import java.net.URISyntaxException
import java.net.URLEncoder
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

/** Готовый разбор (после постобработки на устройстве). */
data class Article(val actName: String, val article: String, val violationReason: String, val adiletUrl: String)
data class Check(val check: String, val status: String, val finding: String)
data class Demand(val demand: String, val response: String, val verdict: String)
data class Classification(val category: String, val branch: String, val adiletSection: String)

data class AnalysisResult(
    val subject: String,
    val demandMatrix: List<Demand>,
    val checks: List<Check>,
    val classification: Classification,
    val analysis: String,
    val articles: List<Article>,
    val draftDocument: String,
)

sealed interface ParsedAnswer {
    data class InScope(val result: AnalysisResult) : ParsedAnswer
    data class OutOfScope(val area: String?) : ParsedAnswer
}

/**
 * Постобработка ответа модели — перенос серверной finalize() (backend/gemini.py) на устройство:
 *  • каждая строка ответа ещё раз проходит через шреддер персональных данных;
 *  • ссылки: АППК → каноническая ссылка adilet.zan.kz на языке пользователя; другие акты — только
 *    adilet.zan.kz/<lang>/docs/<ID>, иначе — поисковый запрос в adilet.zan.kz;
 *  • статьи иностранного права и уголовного законодательства исключаются; если проект всё же ссылается
 *    на уголовный закон, проверка «wording_risk» поднимается до «risk»;
 *  • маркировка по ст. 21 Закона РК № 230-VIII — гарантированно первая строка проекта;
 *  • пустые поля «Дата / Подпись» удаляются (документ подписывается ЭЦП).
 */
object ResultFinalizer {

    /**
     * Регулярное выражение как в Python (re.I): классы слов, границ и пробелов понимают кириллицу и казахские
     * буквы (\w, \b переводятся в явные Unicode-классы в Rx.portable — одинаково на Android и JVM). Иначе «Уголовн» + класс слова не совпадает с «Уголовный» (ошибка v1.0.0:
     * полные названия кодексов не отсекались, работали только сокращения вроде «УК РК»).
     */
    private fun uni(regex: String): SafeRegex = SafeRegex(regex, Rx.CI)

    /** Без учёта регистра (как RegexOption.IGNORE_CASE), с ленивой безопасной компиляцией. */
    private fun ci(regex: String): SafeRegex = SafeRegex(regex, Rx.CI)

    // ---------------------------------------------------------------- валидатор ссылок adilet.zan.kz
    private val APPC_RX = ci(
        "АППК|ӘРПК|процедурно-процессуальн|рәсімдік-процестік|administrative\\s+procedur|\\bAPPC\\b|K2000000350",
    )
    private val ADILET_DOC_RX = SafeRegex("^/(rus|kaz|eng)/docs/([A-Z][0-9]{9,10}_?)/?$")
    private val URL_LANG = mapOf("ru" to "rus", "kk" to "kaz", "en" to "rus")
    private val FOREIGN_RX = uni("Федеральн|Российск\\w*\\s+Федерац|\\bРФ\\b|Russian\\s+Federation|Ресей")
    // как _CRIMINAL_RX сервера (re.IGNORECASE; \w — Unicode, как в Python 3)
    private val CRIMINAL_RX = uni(
        "Уголовн\\w*\\s+кодекс|\\bУК\\s*(?:РК|Республики)|\\bУПК\\b|Қылмыстық\\s+кодекс|\\bҚК\\b|Criminal\\s+Code",
    )

    fun isForeign(actName: String?): Boolean = FOREIGN_RX.regex.containsMatchIn(actName ?: "")
    fun isCriminal(text: String?): Boolean = CRIMINAL_RX.regex.containsMatchIn(text ?: "")
    fun adiletSearch(query: String?, lang: String): String {
        val q = (query ?: "").replace(WHITESPACE.regex, " ").trim().take(120)
            .ifEmpty { "Административный процедурно-процессуальный кодекс" }
        val enc = URLEncoder.encode(q, "UTF-8").replace("+", "%20")
        return "https://adilet.zan.kz/${URL_LANG[lang] ?: "rus"}/search/docs/fulltext=$enc"
    }

    /** Единственные ссылки, которые видит пользователь. */
    fun adiletUrl(url: String?, actName: String?, lang: String): String {
        val u = (url ?: "").trim()
        val act = (actName ?: "").trim()
        if (APPC_RX.regex.containsMatchIn(act) || "K2000000350" in u) return Prompts.APPC_URL[lang] ?: Prompts.ADILET_RU
        val docPath = try {
            val uri = URI(u)
            val ok = (uri.scheme == "https" || uri.scheme == "http") && uri.host == "adilet.zan.kz" && uri.port == -1 &&
                uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null
            if (ok) ADILET_DOC_RX.regex.matchEntire(uri.rawPath ?: "") else null
        } catch (e: URISyntaxException) {
            null
        }
        if (docPath != null) return "https://adilet.zan.kz/${docPath.groupValues[1]}/docs/${docPath.groupValues[2]}"
        return adiletSearch(act, lang)
    }

    private val WHITESPACE = SafeRegex("\\s+")
    private val MANY_NEWLINES = SafeRegex("\n{3,}")
    private val CODE_FENCE = SafeRegex("^```(?:json)?\\s*|\\s*```$")
    // ---------------------------------------------------------------- служебные строки и маркировка
    private val SIGN_WORDS = ci("дата|күні|date|подпись|қолы|signature|фио|т\\.\\s*а\\.\\s*ә\\.?|full\\s+name")
    private val SIGN_FILLER = SafeRegex("[\\s_:.\\-–—/\\\\|*]+|\\[[^\\]]{0,20}\\]")
    private val OLD_NAME_RX = uni("(?:ИИ|ЖИ|AI)[\\s\\-‑–]*(?:юрист|заңгер|lawyer)\\w*")
    private val NEW_NAME = mapOf("ru" to "ИИ-анализатор отписок", "kk" to "Жауаптарды ЖИ-талдағыш", "en" to "AI Response Analyzer")
    private val SERVICE_RX = ci("^\\s*\\[(?:Справочный проект|Анықтамалық жоба|Reference draft)[^\\]]*\\]\\s*$")

    private fun isSignLine(line: String): Boolean {
        if (!SIGN_WORDS.regex.containsMatchIn(line)) return false
        return SIGN_FILLER.regex.replace(SIGN_WORDS.regex.replace(line, ""), "").isEmpty()
    }

    fun stripService(text: String): String =
        text.lines().filterNot(::isSignLine).joinToString("\n").replace(MANY_NEWLINES.regex, "\n\n").trim()

    fun rename(text: String, lang: String): String = OLD_NAME_RX.regex.replace(text, NEW_NAME[lang] ?: NEW_NAME.getValue("ru"))

    /** Проект в том виде, в каком его получает пользователь: маркировка ИИ — гарантированно первой строкой. */
    fun markDraft(text: String, lang: String): String {
        val line = Prompts.SERVICE_LINE[lang] ?: Prompts.SERVICE_LINE.getValue("ru")
        val body = stripService(rename(text, lang)).lines()
            .filterNot { SERVICE_RX.regex.matches(it) || line in it }
            .joinToString("\n")
            .replace(MANY_NEWLINES.regex, "\n\n").trim()
        return if (body.isNotEmpty()) "$line\n\n$body" else line
    }

    fun sources(text: String, lang: String): String = "${text.trimEnd()}\n\n${Prompts.SOURCES[lang] ?: Prompts.SOURCES.getValue("ru")}"

    val WORDING_NOTE = mapOf(
        "ru" to "K-Ai: в проекте есть ссылка на уголовный закон — в административном споре по АППК РК такие обвинения " +
            "недопустимы без приговора суда; уберите или переформулируйте.",
        "kk" to "K-Ai: жобада қылмыстық заңға сілтеме бар — ӘРПК бойынша әкімшілік дауда сот үкімінсіз мұндай айыптауларға " +
            "жол берілмейді; алып тастаңыз немесе қайта тұжырымдаңыз.",
        "en" to "K-Ai: the draft cites the criminal law — in an administrative APPC dispute such accusations are not " +
            "admissible without a court verdict; remove or rephrase them.",
    )

    /** Дисклеймер о справочном характере (показывается и копируется вместе с разбором). */
    val DISCLAIMER = mapOf(
        "ru" to "⚠️ Разбор и проект документа подготовлены искусственным интеллектом (маркировка по Закону РК " +
            "№ 230-VIII «Об искусственном интеллекте»), носят исключительно справочный характер и не являются " +
            "юридической консультацией. Проверьте каждую норму по ИПС «Әділет» (adilet.zan.kz) перед подачей; " +
            "ответственность за содержание подаваемого документа несёт заявитель.",
        "kk" to "⚠️ Талдау мен құжат жобасын жасанды интеллект дайындады (ҚР «Жасанды интеллект туралы» № 230-VIII Заңы " +
            "бойынша таңбаланған), тек анықтамалық сипатта және заң кеңесі болып табылмайды. Берер алдында әр норманы " +
            "«Әділет» АҚЖ-да (adilet.zan.kz) тексеріңіз; берілетін құжаттың мазмұнына өтініш беруші жауапты.",
        "en" to "⚠️ The analysis and the draft were prepared by artificial intelligence (labelled under Law of the RK " +
            "No. 230-VIII «On Artificial Intelligence»), are for reference only and are not legal advice. Check every " +
            "provision in the Adilet database (adilet.zan.kz) before filing; the applicant is responsible for the document.",
    )

    // ---------------------------------------------------------------- разбор JSON модели
    /** Все постоянные выражения постобработки (для проверки компиляции в тестах). */
    internal fun allPatterns(): List<SafeRegex> = listOf(
        APPC_RX, ADILET_DOC_RX, FOREIGN_RX, CRIMINAL_RX, WHITESPACE, MANY_NEWLINES, CODE_FENCE, SIGN_WORDS, SIGN_FILLER, OLD_NAME_RX, SERVICE_RX,
    )

    fun parseJson(text: String): JSONObject? {
        var t = text.trim()
        if (t.startsWith("```")) t = t.replace(CODE_FENCE.regex, "")
        return try {
            JSONObject(t)
        } catch (e: JSONException) {
            null
        }
    }

    private fun s(v: Any?, limit: Int = 20_000): String = (v as? String)?.trim()?.take(limit) ?: ""

    private fun JSONObject.arr(key: String): List<JSONObject> {
        val a = optJSONArray(key) ?: JSONArray()
        return (0 until a.length()).mapNotNull { a.optJSONObject(it) }
    }

    /** Пригоден ли ответ (как _valid_result на сервере). */
    fun isValid(obj: JSONObject): Boolean {
        val status = obj.opt("status")
        if (status == "out_of_scope") return true
        if (status != "in_scope") return false
        val arts = obj.arr("articles").filter { s(it.opt("article")).isNotEmpty() && s(it.opt("violation_reason")).isNotEmpty() }
        val checks = obj.arr("checks").filter { it.opt("check") in Prompts.CHECKS }
        return s(obj.opt("analysis")).isNotEmpty() && s(obj.opt("draft_document")).isNotEmpty() &&
            arts.isNotEmpty() && checks.isNotEmpty() && obj.optJSONObject("classification") != null
    }

    fun parse(text: String, lang: String): ParsedAnswer? {
        val obj = parseJson(text) ?: return null
        if (!isValid(obj)) return null
        if (obj.opt("status") == "out_of_scope") {
            return ParsedAnswer.OutOfScope(areaOf(obj))
        }
        return ParsedAnswer.InScope(finalize(obj, lang))
    }

    /** Область отказа модели (как _area на сервере): только из списка AREAS. */
    fun areaOf(obj: JSONObject): String? = s(obj.opt("area")).lowercase().takeIf { it in Prompts.AREAS }

    private fun clean(v: String): String = PiiShredder.clean(v).text

    fun finalize(obj: JSONObject, lang: String): AnalysisResult {
        fun c(v: Any?, limit: Int = 20_000) = rename(clean(s(v, limit)), lang)
        val cls = obj.optJSONObject("classification") ?: JSONObject()
        val articles = obj.arr("articles").mapNotNull { a ->
            val act = c(a.opt("act_name"), 300)
            val art = c(a.opt("article"), 300)
            val why = stripService(c(a.opt("violation_reason"), 3000))
            if (art.isEmpty() || why.isEmpty() || isForeign(act) || isCriminal(act)) {
                null
            } else {
                Article(act, art, why, adiletUrl(s(a.opt("adilet_url"), 500), act, lang))
            }
        }.take(12)
        val got = LinkedHashMap<String, Check>()
        for (x in obj.arr("checks")) {
            val key = x.opt("check") as? String ?: continue
            if (key !in Prompts.CHECKS || key in got) continue
            val st = (x.opt("status") as? String)?.takeIf { it in Prompts.CHECK_STATUSES } ?: "insufficient_data"
            got[key] = Check(key, st, stripService(c(x.opt("finding"), 2000)))
        }
        val checks = Prompts.CHECKS.map { got[it] ?: Check(it, "not_checked", "") }.toMutableList()
        val matrix = obj.arr("demand_matrix").filter { s(it.opt("demand")).isNotEmpty() }.map { m ->
            Demand(
                c(m.opt("demand"), 1000),
                c(m.opt("response"), 1500),
                (m.opt("verdict") as? String)?.takeIf { it in Prompts.VERDICTS } ?: "not_applicable",
            )
        }.take(30)
        val draft = markDraft(clean(s(obj.opt("draft_document"), 30_000)), lang)
        if (isCriminal(draft)) {
            val i = Prompts.CHECKS.indexOf("wording_risk")
            val w = checks[i]
            val note = WORDING_NOTE[lang] ?: WORDING_NOTE.getValue("ru")
            checks[i] = w.copy(status = "risk", finding = if (w.finding.isNotEmpty()) "${w.finding} $note" else note)
        }
        return AnalysisResult(
            subject = c(obj.opt("subject"), 2000),
            demandMatrix = matrix,
            checks = checks,
            classification = Classification(
                c(cls.opt("category"), 500),
                c(cls.opt("branch"), 500),
                c(cls.opt("adilet_section"), 500),
            ),
            analysis = stripService(c(obj.opt("analysis"))),
            articles = articles,
            draftDocument = draft,
        )
    }
}
