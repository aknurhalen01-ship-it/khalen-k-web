package com.khalenk.kai.appk.ai

import org.json.JSONException
import org.json.JSONObject

/** Одно событие потока streamGenerateContent?alt=sse. */
data class SseChunk(
    /** Текст частей ответа в этом событии (может быть пустым). */
    val text: String,
    /** finishReason кандидата, если пришёл (STOP, MAX_TOKENS, SAFETY, …). */
    val finishReason: String?,
    /** Ошибка внутри потока: {"error": {...}}. */
    val error: GeminiError?,
    /** Причина блокировки запроса (promptFeedback.blockReason). */
    val blockReason: String? = null,
)

data class GeminiError(val code: Int, val status: String, val message: String)

/**
 * Разбор Server-Sent Events от Gemini: строки `data: {...}`, событие заканчивается пустой строкой.
 * Комментарии (`:`), поля event/id/retry игнорируются. Сборка полного ответа — [Assembler].
 */
class SseParser {
    private val data = StringBuilder()

    /** Подать одну строку (без перевода строки). Возвращает событие, когда оно завершено. */
    fun feed(line: String): SseChunk? {
        if (line.isEmpty()) return flush()
        if (line.startsWith(":")) return null
        val colon = line.indexOf(':')
        val field = if (colon < 0) line else line.substring(0, colon)
        var value = if (colon < 0) "" else line.substring(colon + 1)
        if (value.startsWith(" ")) value = value.substring(1)
        if (field == "data") {
            if (data.isNotEmpty()) data.append('\n')
            data.append(value)
        }
        return null
    }

    /** Завершить поток: последнее событие без пустой строки в конце тоже учитывается. */
    fun flush(): SseChunk? {
        if (data.isEmpty()) return null
        val payload = data.toString()
        data.setLength(0)
        if (payload.trim() == "[DONE]") return null
        return parseEvent(payload)
    }

    companion object {
        fun parseEvent(payload: String): SseChunk {
            val json = try {
                JSONObject(payload)
            } catch (e: JSONException) {
                return SseChunk("", null, GeminiError(0, "MALFORMED_EVENT", "Gemini прислал повреждённое событие потока"))
            }
            json.optJSONObject("error")?.let { return SseChunk("", null, errorOf(it)) }
            val block = json.optJSONObject("promptFeedback")?.optString("blockReason")?.takeIf { it.isNotEmpty() }
            val cand = json.optJSONArray("candidates")?.optJSONObject(0)
            val parts = cand?.optJSONObject("content")?.optJSONArray("parts")
            val text = StringBuilder()
            if (parts != null) {
                for (i in 0 until parts.length()) {
                    val p = parts.optJSONObject(i) ?: continue
                    // «мысли» модели (thought=true) в ответ не попадают
                    if (p.optBoolean("thought", false)) continue
                    text.append(p.optString("text", ""))
                }
            }
            val finish = cand?.optString("finishReason")?.takeIf { it.isNotEmpty() }
            return SseChunk(text.toString(), finish, null, block)
        }

        fun errorOf(err: JSONObject): GeminiError = GeminiError(
            code = err.optInt("code", 0),
            status = err.optString("status", "").takeIf { Regex("[A-Z_]{1,40}").matches(it) } ?: "",
            message = err.optString("message", "").take(400),
        )

        /** Тело ошибки HTTP (JSON Google или что угодно). */
        fun errorBody(httpCode: Int, body: String): GeminiError {
            val err = try {
                JSONObject(body).optJSONObject("error")
            } catch (e: JSONException) {
                null
            }
            return if (err != null) errorOf(err).let { if (it.code == 0) it.copy(code = httpCode) else it } else GeminiError(httpCode, "", "")
        }
    }

    /** Сборка ответа из чанков. */
    class Assembler {
        private val sb = StringBuilder()
        var finishReason: String? = null
            private set
        var blockReason: String? = null
            private set

        val text: String get() = sb.toString()

        fun add(chunk: SseChunk) {
            sb.append(chunk.text)
            chunk.finishReason?.let { finishReason = it }
            chunk.blockReason?.let { blockReason = it }
        }
    }
}
