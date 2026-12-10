package com.khalenk.kai.appk.update

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.util.Log
import com.khalenk.kai.appk.auth.PublicKeyField
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import javax.net.ssl.HttpsURLConnection
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext

/** Откуда берётся version.json; бросает [IOException] при отсутствии сети, таймауте и ошибке HTTP. */
fun interface VersionFeed {
    suspend fun fetch(): String
}

/** Один GET version.json: таймауты 3 с, без cookies и идентификаторов, ответ не больше 16 КБ. */
class HttpsVersionFeed(private val url: String = UpdateConfig.VERSION_URL) : VersionFeed {
    override suspend fun fetch(): String = withContext(Dispatchers.IO) {
        val connection = try {
            URL(url).openConnection() as? HttpsURLConnection
        } catch (e: IllegalArgumentException) {
            throw IOException("Bad update URL", e)
        } ?: throw IOException("Update URL is not HTTPS")
        try {
            connection.instanceFollowRedirects = false
            connection.requestMethod = "GET"
            connection.connectTimeout = TIMEOUT_MS
            connection.readTimeout = TIMEOUT_MS
            connection.useCaches = false
            connection.setRequestProperty("Accept", "application/json")
            connection.setRequestProperty("User-Agent", "K-Ai-APPK")
            val code = connection.responseCode
            if (code != HttpURLConnection.HTTP_OK) throw IOException("HTTP $code")
            connection.inputStream.use(::readLimited)
        } catch (e: SecurityException) {
            throw IOException("Network access refused", e)
        } finally {
            connection.disconnect()
        }
    }

    private fun readLimited(input: InputStream): String {
        val out = ByteArrayOutputStream()
        val buffer = ByteArray(4_096)
        while (true) {
            val read = input.read(buffer)
            if (read < 0) break
            out.write(buffer, 0, read)
            if (out.size() > MAX_BYTES) throw IOException("version.json is too large")
        }
        return out.toString(Charsets.UTF_8.name())
    }

    private companion object {
        const val TIMEOUT_MS = 3_000
        const val MAX_BYTES = 16 * 1_024
    }
}

fun Context.hasInternet(): Boolean {
    val connectivity = getSystemService(ConnectivityManager::class.java) ?: return false
    val capabilities = connectivity.getNetworkCapabilities(connectivity.activeNetwork) ?: return false
    return capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
}

/**
 * Читает https://khalen-k.com/kai/appk/version.json при каждом запуске (если есть сеть) и по кнопке
 * «Проверить обновления». Любая неудача (нет сети, сервер недоступен, таймаут, битый файл) → [UpdateCheckResult.Failed]
 * и НЕ влияет на работу: анализ идёт напрямую в Gemini API без khalen-k.com.
 */
class UpdateChecker(
    private val feed: VersionFeed,
    private val isOnline: () -> Boolean,
    private val currentVersionCode: Int,
    private val lockStore: ServiceLockStore,
    /** Общий бесплатный ключ "publicApiKey": сохраняется, чтобы его можно было заменить/отключить без пересборки. */
    private val onPublicKey: (PublicKeyField) -> Unit = {},
    /** Последнее известное значение "smasDisabled" (сохранено в настройках; по умолчанию true). */
    initialSmasDisabled: Boolean = SmasFlag.DEFAULT,
    /** Новое значение "smasDisabled" из version.json — сохраняется, чтобы работать и без сети. */
    private val onSmasDisabled: (Boolean) -> Unit = {},
) {
    /** Иски в СМАС временно на доработке: управляется переключателем в ME на khalen-k.com без перевыпуска APK. */
    private val _smasDisabled = MutableStateFlow(initialSmasDisabled)
    val smasDisabled: StateFlow<Boolean> = _smasDisabled.asStateFlow()

    private val _available = MutableStateFlow<UpdateInfo?>(null)
    val available: StateFlow<UpdateInfo?> = _available.asStateFlow()

    /** Ссылка «Поддержать проект»: из version.json (поле donateUrl) или DEFAULT_DONATE_URL; null — раздел скрыт. */
    private val _donateUrl = MutableStateFlow<String?>(UpdateConfig.DEFAULT_DONATE_URL)
    val donateUrl: StateFlow<String?> = _donateUrl.asStateFlow()

    suspend fun checkOnStart(): UpdateCheckResult = if (!isOnline()) UpdateCheckResult.Skipped else check()

    suspend fun checkNow(): UpdateCheckResult = check()

    fun dismiss() {
        _available.value = null
    }

    private suspend fun check(): UpdateCheckResult {
        val text = try {
            feed.fetch()
        } catch (e: IOException) {
            Log.i(TAG, "Проверка обновлений пропущена: ${e.javaClass.simpleName}")
            return UpdateCheckResult.Failed
        }
        UpdateManifestParser.parseService(text)?.let { lockStore.apply(it) }
        _donateUrl.value = DonateLink.resolve(text)
        PublicKeyField.parse(text).takeIf { it != PublicKeyField.Absent }?.let(onPublicKey)
        SmasFlag.parse(text)?.let { disabled ->
            _smasDisabled.value = disabled
            onSmasDisabled(disabled)
        }
        val info = UpdateManifestParser.parse(text) ?: return UpdateCheckResult.Failed
        if (info.versionCode <= currentVersionCode) {
            _available.value = null
            return UpdateCheckResult.UpToDate
        }
        _available.value = info
        return UpdateCheckResult.Available(info)
    }

    private companion object {
        const val TAG = "UpdateChecker"
    }
}
