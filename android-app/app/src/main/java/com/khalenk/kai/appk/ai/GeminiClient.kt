package com.khalenk.kai.appk.ai

import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject

/** Чем подписан запрос к Gemini. Ключ не проходит через khalen-k.com. */
sealed interface Credential {
    /**
     * Ключ Google AI Studio (`AIza…` или `AQ.…`): заголовок `x-goog-api-key`, никогда не в URL.
     * [shared] — общий бесплатный ключ из version.json / резервный ключ сборки, иначе личный ключ пользователя.
     */
    data class ApiKey(val key: String, val shared: Boolean = false) : Credential {
        override fun toString(): String = "ApiKey(shared=$shared)"
    }
}

/** Ответ Gemini с кодом ошибки — показывается пользователю как есть, без подмены текста. */
class GeminiHttpException(val httpCode: Int, val error: GeminiError, val model: String) :
    IOException("HTTP $httpCode ${error.status}".trim()) {
    val isAuth: Boolean get() = httpCode == 401 || httpCode == 403
}

/** Поток оборвался ошибкой внутри SSE или пустым/усечённым ответом. */
class GeminiStreamException(val reason: String, val model: String, val error: GeminiError? = null) : IOException(reason)

/**
 * Прямой вызов официального Gemini API со смартфона:
 * `POST https://generativelanguage.googleapis.com/v1beta/models/<MODEL>:streamGenerateContent?alt=sse`.
 * Никакого прокси, никакого сервера khalen-k.com. Ничего, кроме кода HTTP, не логируется.
 */
class GeminiClient(
    private val baseUrl: String = DEFAULT_BASE_URL,
    private val http: OkHttpClient = defaultHttp(),
    /**
     * Заголовки X-Android-Package / X-Android-Cert: позволяют ограничить общий ключ в Google Cloud Console
     * только приложением com.khalenk.kai.appk с сертификатом CN=Khalen K.
     */
    private val appHeaders: Map<String, String> = emptyMap(),
) {
    /**
     * Один запуск модели [model] в потоке. [onText] получает накопленный текст после каждого чанка.
     * Возвращает полный текст ответа. Бросает [GeminiHttpException], [GeminiStreamException] или [IOException].
     */
    suspend fun stream(
        model: String,
        credential: Credential,
        payload: JSONObject,
        onText: (String) -> Unit,
    ): String = withContext(Dispatchers.IO) {
        val url = "${baseUrl.trimEnd('/')}/v1beta/models/$model:streamGenerateContent?alt=sse"
        val builder = Request.Builder()
            .url(url)
            .post(payload.toString().toRequestBody(JSON))
            .header("Accept", "text/event-stream")
        when (credential) {
            is Credential.ApiKey -> builder.header("x-goog-api-key", credential.key)
        }
        appHeaders.forEach { (name, value) -> builder.header(name, value) }
        http.newCall(builder.build()).execute().use { response ->
            if (!response.isSuccessful) {
                val body = response.body?.let { readLimited(it) } ?: ""
                throw GeminiHttpException(response.code, SseParser.errorBody(response.code, body), model)
            }
            val source = response.body?.source() ?: throw GeminiStreamException("EMPTY_BODY", model)
            val parser = SseParser()
            val acc = SseParser.Assembler()
            while (true) {
                currentCoroutineContext().ensureActive()
                val line = source.readUtf8Line() ?: break
                val chunk = parser.feed(line) ?: continue
                chunk.error?.let { throw GeminiStreamException(it.status.ifEmpty { "STREAM_ERROR" }, model, it) }
                acc.add(chunk)
                if (chunk.text.isNotEmpty()) onText(acc.text)
            }
            parser.flush()?.let { chunk ->
                chunk.error?.let { throw GeminiStreamException(it.status.ifEmpty { "STREAM_ERROR" }, model, it) }
                acc.add(chunk)
                if (chunk.text.isNotEmpty()) onText(acc.text)
            }
            acc.blockReason?.let { throw GeminiStreamException("BLOCKED_$it", model) }
            when (acc.finishReason) {
                null, "STOP" -> Unit
                else -> throw GeminiStreamException("FINISH_${acc.finishReason}", model)
            }
            if (acc.text.isBlank()) throw GeminiStreamException("EMPTY_ANSWER", model)
            acc.text
        }
    }

    private fun readLimited(body: okhttp3.ResponseBody): String = try {
        val src = body.source()
        src.request(MAX_ERROR_BYTES)
        src.buffer.readUtf8(minOf(src.buffer.size, MAX_ERROR_BYTES))
    } catch (e: IOException) {
        ""
    }

    companion object {
        const val DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com"
        private val JSON = "application/json; charset=utf-8".toMediaType()
        private const val MAX_ERROR_BYTES = 16L * 1024

        fun defaultHttp(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(20, TimeUnit.SECONDS)
            .readTimeout(90, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .callTimeout(180, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .followRedirects(false)
            .build()
    }
}
