package com.khalenk.kai.appk.ai

import org.json.JSONArray
import org.json.JSONObject

/** Корректный ответ модели по схеме сервера — общий для тестов. */
object TestAnswers {
    fun inScope(): JSONObject = JSONObject()
        .put("status", "in_scope")
        .put("area", "none")
        .put("subject", "Освещение двора")
        .put("demand_matrix", JSONArray().put(JSONObject().put("demand", "Установить фонари").put("response", "Нет бюджета").put("verdict", "formal")))
        .put("checks", JSONArray().put(JSONObject().put("check", "competence").put("status", "ok").put("finding", "Подписал аким")))
        .put("classification", JSONObject().put("category", "Отписка").put("branch", "Административное право").put("adilet_section", "Глава 8"))
        .put("analysis", "Ответ формальный.")
        .put("articles", JSONArray().put(JSONObject().put("act_name", "АППК РК").put("article", "ст. 79").put("violation_reason", "нет мотивировки").put("adilet_url", "")))
        .put("draft_document", "В акимат района\nЖАЛОБА\nПрошу рассмотреть по существу.")

    /** Тело SSE: ответ порезан на [parts] кусков, по одному событию `data:` на кусок. */
    fun sse(answer: String, parts: Int = 3, finish: String = "STOP"): String {
        val size = (answer.length + parts - 1) / parts
        val chunks = answer.chunked(size.coerceAtLeast(1))
        val sb = StringBuilder()
        chunks.forEachIndexed { i, c ->
            val cand = JSONObject().put("content", JSONObject().put("role", "model").put("parts", JSONArray().put(JSONObject().put("text", c))))
            if (i == chunks.lastIndex) cand.put("finishReason", finish)
            sb.append("data: ").append(JSONObject().put("candidates", JSONArray().put(cand))).append("\r\n\r\n")
        }
        return sb.toString()
    }

    fun googleError(code: Int, status: String, message: String): String =
        JSONObject().put("error", JSONObject().put("code", code).put("status", status).put("message", message)).toString()
}
