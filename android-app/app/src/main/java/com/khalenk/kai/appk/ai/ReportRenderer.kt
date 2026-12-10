package com.khalenk.kai.appk.ai

/** Готовый разбор → обычный текст (.txt, копирование, архив) или Markdown (.md). Перенос render_text сервера. */
object ReportRenderer {

    private val HEADINGS = mapOf(
        "ru" to mapOf(
            "subject" to "ПРЕДМЕТ СПОРА", "run" to "ПРОГОН И ПРОВЕРКИ ИИ", "matrix" to "ТРЕБОВАНИЯ И ОТВЕТ",
            "cls" to "КЛАССИФИКАЦИЯ (АППК РК / ИПС «Әділет»)", "category" to "Категория", "branch" to "Отрасль права",
            "section" to "Раздел", "analysis" to "ПРАВОВОЙ РАЗБОР", "articles" to "НАРУШЕННЫЕ НОРМЫ",
            "complaint" to "ПРОЕКТ ЖАЛОБЫ (eOtinish)", "smas" to "ПРОЕКТ АДМИНИСТРАТИВНОГО ИСКА (СМАС)",
            "application" to "ПРОЕКТ ОБРАЩЕНИЯ В ГОСОРГАН (eOtinish)", "answer" to "ответ",
        ),
        "kk" to mapOf(
            "subject" to "ДАУДЫҢ МӘНІ", "run" to "ЖИ ТЕКСЕРУЛЕРІ", "matrix" to "ТАЛАПТАР ЖӘНЕ ЖАУАП",
            "cls" to "ЖІКТЕУ (ӘРПК / «Әділет» НҚА АЖ)", "category" to "Санат", "branch" to "Құқық саласы",
            "section" to "Бөлім", "analysis" to "ҚҰҚЫҚТЫҚ ТАЛДАУ", "articles" to "БҰЗЫЛҒАН НОРМАЛАР",
            "complaint" to "ШАҒЫМ ЖОБАСЫ (eOtinish)", "smas" to "ӘКІМШІЛІК ТАЛАП АРЫЗ ЖОБАСЫ (МАӘС)",
            "application" to "МЕМЛЕКЕТТІК ОРГАНҒА ӨТІНІШ ЖОБАСЫ (eOtinish)", "answer" to "жауап",
        ),
        "en" to mapOf(
            "subject" to "SUBJECT OF THE DISPUTE", "run" to "AI RUN AND CHECKS", "matrix" to "DEMANDS AND THE RESPONSE",
            "cls" to "CLASSIFICATION (APPC RK / Adilet)", "category" to "Category", "branch" to "Branch of law",
            "section" to "Section", "analysis" to "LEGAL ANALYSIS", "articles" to "VIOLATED PROVISIONS",
            "complaint" to "DRAFT COMPLAINT (eOtinish)", "smas" to "DRAFT ADMINISTRATIVE CLAIM (SIAC)",
            "application" to "DRAFT APPLICATION TO A STATE BODY (eOtinish)", "answer" to "response",
        ),
    )
    val CHECK_LABELS = mapOf(
        "ru" to mapOf(
            "competence" to "Компетенция органа и полномочия подписанта", "deadlines" to "Сроки и процедура (ст. 76 АППК РК)",
            "hearing" to "Право на заслушивание (ст. 73 АППК РК)", "act_requisites" to "Реквизиты и мотивировка акта (ст. 79–80 АППК РК)",
            "jurisdiction" to "Подсудность и подведомственность", "pretrial" to "Досудебный порядок (ст. 91 АППК РК)",
            "wording_risk" to "Риски и корректность формулировок",
        ),
        "kk" to mapOf(
            "competence" to "Органның құзыреті және қол қоюшының өкілеттігі", "deadlines" to "Мерзімдер мен рәсім (ӘРПК 76-бап)",
            "hearing" to "Тыңдалу құқығы (ӘРПК 73-бап)", "act_requisites" to "Актінің деректемелері мен уәжі (ӘРПК 79–80-баптар)",
            "jurisdiction" to "Соттылық және ведомстволық бағыныстылық", "pretrial" to "Сотқа дейінгі тәртіп (ӘРПК 91-бап)",
            "wording_risk" to "Тәуекелдер және тұжырымдардың дұрыстығы",
        ),
        "en" to mapOf(
            "competence" to "Competence of the body and the signer's authority", "deadlines" to "Time limits and procedure (Art. 76 APPC)",
            "hearing" to "Right to be heard (Art. 73 APPC)", "act_requisites" to "Requisites and reasoning of the act (Art. 79–80 APPC)",
            "jurisdiction" to "Jurisdiction and competence of the court / body", "pretrial" to "Pre-trial procedure (Art. 91 APPC)",
            "wording_risk" to "Risks and correctness of the wording",
        ),
    )
    val STATUS_LABELS = mapOf(
        "ru" to mapOf(
            "ok" to "соблюдено", "violation" to "нарушение", "risk" to "риск", "not_applicable" to "неприменимо",
            "insufficient_data" to "недостаточно данных", "not_checked" to "не проверено ИИ",
        ),
        "kk" to mapOf(
            "ok" to "сақталған", "violation" to "бұзушылық", "risk" to "тәуекел", "not_applicable" to "қолданылмайды",
            "insufficient_data" to "деректер жеткіліксіз", "not_checked" to "ЖИ тексермеді",
        ),
        "en" to mapOf(
            "ok" to "complied with", "violation" to "violation", "risk" to "risk", "not_applicable" to "not applicable",
            "insufficient_data" to "insufficient data", "not_checked" to "not checked by the AI",
        ),
    )
    val VERDICT_LABELS = mapOf(
        "ru" to mapOf(
            "answered" to "ответил по существу", "formal" to "формальная отписка", "ignored" to "проигнорировано",
            "substituted" to "подмена предмета", "not_applicable" to "ответа нет",
        ),
        "kk" to mapOf(
            "answered" to "мәні бойынша жауап берді", "formal" to "формальды жауап", "ignored" to "елеусіз қалды",
            "substituted" to "мәні ауыстырылды", "not_applicable" to "жауап жоқ",
        ),
        "en" to mapOf(
            "answered" to "answered on the merits", "formal" to "formal brush-off", "ignored" to "ignored",
            "substituted" to "subject substituted", "not_applicable" to "no response yet",
        ),
    )

    fun heading(lang: String, key: String): String = (HEADINGS[lang] ?: HEADINGS.getValue("ru"))[key] ?: key
    fun checkLabel(lang: String, key: String): String = (CHECK_LABELS[lang] ?: CHECK_LABELS.getValue("ru"))[key] ?: key
    fun statusLabel(lang: String, key: String): String = (STATUS_LABELS[lang] ?: STATUS_LABELS.getValue("ru"))[key] ?: key
    fun verdictLabel(lang: String, key: String): String = (VERDICT_LABELS[lang] ?: VERDICT_LABELS.getValue("ru"))[key] ?: key

    /** Обычный текст: копирование, «Поделиться», .txt и архив. */
    fun renderText(r: AnalysisResult, lang: String, target: Prompts.Target): String {
        val h = { k: String -> heading(lang, k) }
        val lines = ArrayList<String>()
        lines += listOf(h("subject"), r.subject.ifEmpty { "—" }, "", h("run"))
        r.checks.forEach { x ->
            lines += "• ${checkLabel(lang, x.check)}: ${statusLabel(lang, x.status)}" + if (x.finding.isNotEmpty()) " — ${x.finding}" else ""
        }
        if (r.demandMatrix.isNotEmpty()) {
            lines += listOf("", h("matrix"))
            r.demandMatrix.forEachIndexed { i, m ->
                lines += "${i + 1}. ${m.demand} — ${verdictLabel(lang, m.verdict)}" +
                    if (m.response.isNotEmpty()) " (${h("answer")}: ${m.response})" else ""
            }
        }
        val c = r.classification
        lines += listOf(
            "", h("cls"), "${h("category")}: ${c.category.ifEmpty { "—" }}", "${h("branch")}: ${c.branch.ifEmpty { "—" }}",
            "${h("section")}: ${c.adiletSection.ifEmpty { "—" }}", "", h("analysis"), r.analysis, "", h("articles"),
        )
        r.articles.forEachIndexed { i, a ->
            lines += listOf("${i + 1}. ${a.article} — ${a.actName}", "   ${a.violationReason}", "   ${a.adiletUrl}")
        }
        lines += listOf("", h(target.key), r.draftDocument)
        val body = ResultFinalizer.sources(lines.joinToString("\n"), lang)
        return "$body\n\n${ResultFinalizer.DISCLAIMER[lang] ?: ResultFinalizer.DISCLAIMER.getValue("ru")}"
    }

    /** Markdown для экспорта в .md. */
    fun renderMarkdown(r: AnalysisResult, lang: String, target: Prompts.Target): String {
        val h = { k: String -> heading(lang, k) }
        val sb = StringBuilder()
        sb.append("# K-Ai APPK\n\n")
        sb.append("## ${h("subject")}\n\n${r.subject.ifEmpty { "—" }}\n\n")
        sb.append("## ${h("run")}\n\n")
        r.checks.forEach { x ->
            sb.append("- **${checkLabel(lang, x.check)}**: ${statusLabel(lang, x.status)}")
            if (x.finding.isNotEmpty()) sb.append(" — ${x.finding}")
            sb.append('\n')
        }
        if (r.demandMatrix.isNotEmpty()) {
            sb.append("\n## ${h("matrix")}\n\n")
            r.demandMatrix.forEachIndexed { i, m ->
                sb.append("${i + 1}. ${m.demand} — *${verdictLabel(lang, m.verdict)}*")
                if (m.response.isNotEmpty()) sb.append(" (${h("answer")}: ${m.response})")
                sb.append('\n')
            }
        }
        val c = r.classification
        sb.append("\n## ${h("cls")}\n\n")
        sb.append("- ${h("category")}: ${c.category.ifEmpty { "—" }}\n")
        sb.append("- ${h("branch")}: ${c.branch.ifEmpty { "—" }}\n")
        sb.append("- ${h("section")}: ${c.adiletSection.ifEmpty { "—" }}\n")
        sb.append("\n## ${h("analysis")}\n\n${r.analysis}\n\n## ${h("articles")}\n\n")
        r.articles.forEachIndexed { i, a ->
            sb.append("${i + 1}. **${a.article}** — ${a.actName}  \n   ${a.violationReason}  \n   [adilet.zan.kz](${a.adiletUrl})\n")
        }
        sb.append("\n## ${h(target.key)}\n\n```text\n${r.draftDocument}\n```\n\n")
        sb.append(Prompts.SOURCES[lang] ?: Prompts.SOURCES.getValue("ru")).append("\n\n")
        sb.append("> ").append(ResultFinalizer.DISCLAIMER[lang] ?: ResultFinalizer.DISCLAIMER.getValue("ru")).append('\n')
        return sb.toString()
    }
}
