package com.khalenk.kai.appk.ai

import org.json.JSONArray
import org.json.JSONObject

/**
 * PUBLIC MIRROR: the prompt texts are replaced by placeholders (closed part of the Open Core).
 *
 * Промпты, схема ответа и параметры генерации — ДОСЛОВНЫЙ перенос с сервера khalen-k.com
 * (backend/gemini.py, модуль «ИИ-анализатор отписок (АППК РК)»).
 *
 * Важно: на сервере анализ ОДНОПРОХОДНЫЙ — один детерминированный вызов generateContent со Structured
 * Output (responseSchema) выполняет и извлечение фактуры (этап 1), и правовую квалификацию с проектом
 * документа (этап 2). Отдельных промптов для двух этапов на сервере нет, поэтому K-Ai APPK отправляет тот
 * же единый промпт без каких-либо добавлений (v1.0.7: своя «рамка» приложения убрана — системный промпт
 * совпадает с серверным побайтно), а этапы прогресса отмечает в те же моменты, что и сервер (см. [Stage]).
 */
object Prompts {

    /** Цепочка моделей сервера (декабрь 2026): lite → flash → резерв; серия 2.5 не используется. */
    val MODELS = listOf("gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-4-hydrogen")

    /** Детерминированный режим сервера: temperature 0.0, topP 0.1, topK 1; без frequency/presencePenalty. */
    const val TEMPERATURE = 0.0
    const val TOP_P = 0.1
    const val TOP_K = 1
    const val MAX_OUTPUT_TOKENS = 8192
    // thinkingConfig на сервере НЕ задаётся — здесь тоже не задаётся.

    const val ADILET_RU = "https://adilet.zan.kz/rus/docs/K2000000350"
    const val ADILET_KZ = "https://adilet.zan.kz/kaz/docs/K2000000350"
    const val ADILET_EN = "https://adilet.zan.kz/eng/docs/K2000000350"
    val APPC_URL = mapOf("ru" to ADILET_RU, "kk" to ADILET_KZ, "en" to ADILET_EN)

    val LANG_NAMES = mapOf("kk" to "казахском (қазақ тілі)", "ru" to "русском", "en" to "английском (English)")

    /**
     * Маркировка ИИ (ст. 21 Закона РК № 230-VIII «Об искусственном интеллекте») — первая строка проекта.
     * Название продукта заменено на «K-Ai APPK (Khalen K)»: приложение работает автономно, без сервера.
     */
    val SERVICE_LINE = mapOf(
        "ru" to "[Справочный проект подготовлен с помощью ИИ-анализатора отписок K-Ai APPK (Khalen K) (ст. 21 Закона РК № 230-VIII) — " +
            "внимательно проверьте текст и удалите эту служебную строку перед подписанием ЭЦП]",
        "kk" to "[Анықтамалық жоба K-Ai APPK (Khalen K) жауаптарды ЖИ-талдағышының көмегімен дайындалды (ҚР № 230-VIII Заңының 21-бабы) — " +
            "ЭЦҚ-мен қол қояр алдында мәтінді мұқият тексеріп, осы қызметтік жолды өшіріңіз]",
        "en" to "[Reference draft prepared using K-Ai APPK (Khalen K) AI Response Analyzer (Art. 21 of Law of RK No. 230-VIII) — " +
            "review carefully and remove this service line before signing with EDS]",
    )

    val SOURCES = mapOf(
        "kk" to "📚 Құқықтық негіз: ҚР Әкімшілік рәсімдік-процестік кодексі, 2020 жылғы 29 маусымдағы № 350-VI " +
            "(«Әділет» НҚА АЖ): $ADILET_KZ · $ADILET_RU",
        "ru" to "📚 Правовая база: Административный процедурно-процессуальный кодекс РК от 29.06.2020 № 350-VI " +
            "(ИПС «Әділет»): $ADILET_RU · $ADILET_KZ",
        "en" to "📚 Legal basis: Administrative Procedural and Process-Related Code of the RK of 29.06.2020 No. 350-VI " +
            "(Adilet legal database): $ADILET_RU · $ADILET_KZ",
    )

    private const val ROLE = """<PRIVATE: not published — the proprietary analyzer prompt is shipped only in the signed APK builds (see NOTICE)>"""

    private const val SCOPE_RULES = """<PRIVATE: not published — the proprietary analyzer prompt is shipped only in the signed APK builds (see NOTICE)>"""

    private const val LAW_RULES = """<PRIVATE: not published — the proprietary analyzer prompt is shipped only in the signed APK builds (see NOTICE)>""" + ADILET_RU + "."

    private const val PII_RULES = """<PRIVATE: not published — the proprietary analyzer prompt is shipped only in the signed APK builds (see NOTICE)>"""

    private const val TASK = """
{target} | {scenario} | {lang} | {service}
"""

    val SYSTEM_PROMPT = ROLE + "\n\n" + SCOPE_RULES + "\n\n" + LAW_RULES + "\n\n" + PII_RULES + TASK

    enum class Target(val key: String, val description: String) {
        COMPLAINT("complaint", "<PRIVATE>"),
        SMAS("smas", "<PRIVATE>"),
        APPLICATION("application", "<PRIVATE>"),
        ;

        companion object {
            fun of(key: String?): Target = entries.firstOrNull { it.key == key } ?: COMPLAINT
        }
    }

    val SCENARIOS = mapOf(
        "both" to "<PRIVATE>",
        "response_only" to "<PRIVATE>",
        "from_scratch" to "<PRIVATE>",
    )

    /** both / response_only / from_scratch — по тому, что пользователь реально загрузил (как на сервере). */
    fun scenarioOf(application: String, response: String, target: Target): String = when {
        target == Target.APPLICATION || response.trim().length < 30 -> "from_scratch"
        application.trim().length >= 30 -> "both"
        else -> "response_only"
    }

    data class Meta(
        val authority: String,
        val appealDate: String,
        val responseDate: String,
        val target: Target,
        val scenario: String,
    )

    fun systemPrompt(meta: Meta, lang: String): String = SYSTEM_PROMPT
        .replace("{target}", meta.target.description)
        .replace("{scenario}", SCENARIOS[meta.scenario] ?: SCENARIOS.getValue("both"))
        .replace("{lang}", LANG_NAMES[lang] ?: LANG_NAMES.getValue("ru"))
        .replace("{service}", SERVICE_LINE[lang] ?: SERVICE_LINE.getValue("ru"))

    fun userPrompt(application: String, response: String, meta: Meta): String {
        val parts = ArrayList<String>()
        if (meta.authority.isNotBlank()) parts.add("Госорган: ${meta.authority}")
        if (meta.appealDate.isNotBlank()) parts.add("Дата обращения: ${meta.appealDate}")
        if (meta.responseDate.isNotBlank()) parts.add("Дата ответа: ${meta.responseDate}")
        val head = parts.joinToString("\n")
        val appTitle = if (meta.scenario == "from_scratch") "ОПИСАНИЕ СИТУАЦИИ / ИСХОДНОЕ ЗАЯВЛЕНИЕ" else "ИСХОДНОЕ ЗАЯВЛЕНИЕ"
        val appBlock = application.trim().ifEmpty { "(заявление не предоставлено)" }
        val respBlock = if (response.trim().length >= 30) response.trim() else "(ответа госоргана нет)"
        return "$head\n\n=== 1. $appTitle (обезличено) ===\n$appBlock\n\n" +
            "=== 2. ОТВЕТ ГОСОРГАНА (обезличен) ===\n$respBlock\n"
    }

    // ---------------------------------------------------------------- Structured Output (responseSchema)
    val AREAS = listOf("criminal", "labour", "offences", "land", "tax", "civil")
    val CHECKS = listOf("competence", "deadlines", "hearing", "act_requisites", "jurisdiction", "pretrial", "wording_risk")
    val CHECK_STATUSES = listOf("ok", "violation", "risk", "not_applicable", "insufficient_data")
    val VERDICTS = listOf("answered", "formal", "ignored", "substituted", "not_applicable")

    private fun str() = JSONObject().put("type", "STRING")
    private fun enumOf(values: List<String>) = str().put("enum", JSONArray(values))
    private fun obj(props: LinkedHashMap<String, JSONObject>): JSONObject {
        val p = JSONObject()
        props.forEach { (k, v) -> p.put(k, v) }
        return JSONObject()
            .put("type", "OBJECT")
            .put("properties", p)
            .put("required", JSONArray(props.keys.toList()))
            .put("propertyOrdering", JSONArray(props.keys.toList()))
    }

    fun resultSchema(): JSONObject = obj(
        linkedMapOf(
            "status" to enumOf(listOf("in_scope", "out_of_scope")),
            "area" to enumOf(listOf("none") + AREAS),
            "subject" to str(),
            "demand_matrix" to JSONObject().put("type", "ARRAY").put(
                "items",
                obj(linkedMapOf("demand" to str(), "response" to str(), "verdict" to enumOf(VERDICTS))),
            ),
            "checks" to JSONObject().put("type", "ARRAY").put(
                "items",
                obj(linkedMapOf("check" to enumOf(CHECKS), "status" to enumOf(CHECK_STATUSES), "finding" to str())),
            ),
            "classification" to obj(linkedMapOf("category" to str(), "branch" to str(), "adilet_section" to str())),
            "analysis" to str(),
            "articles" to JSONObject().put("type", "ARRAY").put(
                "items",
                obj(
                    linkedMapOf(
                        "act_name" to str(),
                        "article" to str(),
                        "violation_reason" to str(),
                        "adilet_url" to str(),
                    ),
                ),
            ),
            "draft_document" to str(),
        ),
    )

    fun generationConfig(): JSONObject = JSONObject()
        .put("temperature", TEMPERATURE)
        .put("topP", TOP_P)
        .put("topK", TOP_K)
        .put("maxOutputTokens", MAX_OUTPUT_TOKENS)
        .put("responseMimeType", "application/json")
        .put("responseSchema", resultSchema())

    fun payload(system: String, user: String): JSONObject = JSONObject()
        .put("systemInstruction", JSONObject().put("parts", JSONArray().put(JSONObject().put("text", system))))
        .put(
            "contents",
            JSONArray().put(
                JSONObject().put("role", "user").put("parts", JSONArray().put(JSONObject().put("text", user))),
            ),
        )
        .put("generationConfig", generationConfig())
}
