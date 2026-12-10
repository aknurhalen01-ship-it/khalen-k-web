package com.khalenk.kai.appk.ai

import java.io.IOException

/**
 * Этапы прогресса — как строки прогресса на khalen-k.com (prog.sanitize / extract / qualify / verify), и
 * отмечаются в те же РЕАЛЬНЫЕ моменты, что события SSE сервера (backend/app.py, _analyze_run + gemini.analyze):
 * SANITIZE — очистка ПДн на устройстве завершена; EXTRACT — подготовка контекста и сценария спора;
 * QUALIFY — один детерминированный прогон Gemini; VERIFY — ссылки «Әділет», фильтр УК/УПК, Zero-PII, маркировка.
 */
enum class Stage { IDLE, SANITIZE, EXTRACT, QUALIFY, VERIFY, DONE }

/** Чем закончился разбор. */
sealed interface AnalysisOutcome {
    data class Success(val result: AnalysisResult, val model: String, val rawJson: String) : AnalysisOutcome

    /** Отказ по тематике — его, как на сайте, выносит только сама модель (статус «out_of_scope»). */
    data class OutOfScope(val area: String?, val model: String) : AnalysisOutcome
}

/** Ключ не принят Google (401/403) — показываем окно подключения ключа AI Studio. */
class AuthRequiredException(val cause401or403: GeminiHttpException) : IOException("AUTH ${cause401or403.httpCode}")

/** Все модели цепочки не дали пригодного ответа. [attempts] — честный список того, что ответил каждый. */
class AllModelsFailedException(val attempts: List<String>, val httpCodes: List<Int> = emptyList()) : IOException(attempts.joinToString("; ")) {
    /** Хотя бы одна модель ответила 429 RESOURCE_EXHAUSTED (исчерпан лимит запросов ключа). */
    val quotaExhausted: Boolean get() = 429 in httpCodes
}

/**
 * Один разбор — перенос gemini.analyze() сервера 1-в-1: НИКАКОГО локального строкового предфильтра (на сервере
 * его нет — природу спора определяет только модель по ПРАВИЛУ №1 системного промпта), один проход по цепочке
 * моделей сервера, по одной попытке на модель, без пауз: любой отказ (429 / 5xx / 400 / сеть / непригодный JSON)
 * → следующая модель. Единственное отличие от сервера: 401/403 → [AuthRequiredException], потому что ключ здесь
 * пользовательский (вызывающий предлагает подключить ключ AI Studio). Никаких шаблонов вместо ответа ИИ.
 */
class AnalysisEngine(
    private val client: GeminiClient,
    private val models: List<String> = Prompts.MODELS,
) {
    suspend fun run(
        credential: Credential,
        application: String,
        response: String,
        meta: Prompts.Meta,
        lang: String,
        onStage: (Stage) -> Unit,
        onPartial: (String) -> Unit,
    ): AnalysisOutcome {
        onStage(Stage.EXTRACT)
        val payload = Prompts.payload(Prompts.systemPrompt(meta, lang), Prompts.userPrompt(application, response, meta))
        val attempts = ArrayList<String>()
        val codes = ArrayList<Int>()
        onStage(Stage.QUALIFY)
        for (model in models) {
            onPartial("")
            val text = try {
                client.stream(model, credential, payload) { partial -> onPartial(partial) }
            } catch (e: GeminiHttpException) {
                if (e.isAuth) throw AuthRequiredException(e)
                attempts += describe(model, e)
                codes += e.httpCode
                continue
            } catch (e: GeminiStreamException) {
                attempts += "$model: ${e.reason}" + (e.error?.message?.takeIf { it.isNotEmpty() }?.let { " — $it" } ?: "")
                continue
            } catch (e: IOException) {
                attempts += "$model: ${e.javaClass.simpleName}" + (e.message?.let { " — $it" } ?: "")
                continue
            }
            val obj = ResultFinalizer.parseJson(text)
            if (obj == null || !ResultFinalizer.isValid(obj)) {
                attempts += "$model: INVALID_JSON_ANSWER"
                continue
            }
            if (obj.opt("status") == "out_of_scope") {
                onStage(Stage.DONE)
                return AnalysisOutcome.OutOfScope(ResultFinalizer.areaOf(obj), model)
            }
            onStage(Stage.VERIFY)
            val result = ResultFinalizer.finalize(obj, lang)
            onStage(Stage.DONE)
            return AnalysisOutcome.Success(result, model, text)
        }
        throw AllModelsFailedException(attempts, codes)
    }

    private fun describe(model: String, e: GeminiHttpException): String {
        val status = e.error.status.ifEmpty { "" }
        val msg = e.error.message.takeIf { it.isNotEmpty() }?.let { " — $it" } ?: ""
        return "$model: HTTP ${e.httpCode} $status$msg".replace("  ", " ")
    }
}
