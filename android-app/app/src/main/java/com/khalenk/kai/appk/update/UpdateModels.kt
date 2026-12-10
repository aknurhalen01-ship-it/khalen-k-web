package com.khalenk.kai.appk.update

import com.khalenk.kai.appk.util.SafeRegex
import java.net.URI
import java.net.URISyntaxException
import java.security.MessageDigest
import java.io.File
import java.io.InputStream
import org.json.JSONException
import org.json.JSONObject

/** Новая версия K-Ai APPK из https://khalen-k.com/kai/appk/version.json. */
data class UpdateInfo(
    val versionCode: Int,
    val versionName: String,
    val changelog: String,
    /** Только https-ссылка на .apk в /kai/appk/ на khalen-k.com. */
    val apkUrl: String,
    /** SHA-256 APK (64 hex в нижнем регистре), проверяется до установки. */
    val sha256: String?,
)

/** Служебная часть version.json. */
data class ServiceManifest(val serviceStatus: String?)

sealed interface UpdateCheckResult {
    data class Available(val info: UpdateInfo) : UpdateCheckResult
    data object UpToDate : UpdateCheckResult

    /** Нет ответа, ошибка сервера, битый файл — тихо игнорируется, приложение работает дальше. */
    data object Failed : UpdateCheckResult

    /** Нет сети — ничего не запрашивалось. */
    data object Skipped : UpdateCheckResult
}

object UpdateConfig {
    const val VERSION_URL = "https://khalen-k.com/kai/appk/version.json"
    const val DOWNLOAD_PAGE = "https://khalen-k.com/kai/appk/"
    const val APK_PATH_PREFIX = "/kai/appk/"
    val ALLOWED_HOSTS = setOf("khalen-k.com", "www.khalen-k.com")

    /** SHA-256 сертификата подписи разработчика CN=Khalen K (тот же ключ, что у K-Chat). */
    const val DEVELOPER_CERT_SHA256 = "8deedeac87c4cec39ab71d32349821e9926d841e6000ded33b362cdb73a62bf0"

    /** SHA-1 того же сертификата — для заголовка X-Android-Cert (ограничение ключа приложением в Google Cloud). */
    const val DEVELOPER_CERT_SHA1 = "910A839E163C86E561BBE62B0521860A0CD6D0DB"

    /** Ссылка «Поддержать проект» по умолчанию; khalen-k.com может заменить её полем "donateUrl" в version.json. */
    const val DEFAULT_DONATE_URL = "https://www.donationalerts.com/r/khalen_k"
}

/**
 * «Административный иск в СМАС» временно на доработке (v1.0.9). Поле "smasDisabled" в version.json
 * отражает переключатель в админ-панели ME на khalen-k.com (тот же флаг, что на сайте).
 * Пока сайт ни разу не ответил — считается true (иски в СМАС недоступны).
 */
object SmasFlag {
    const val DEFAULT = true

    /** true / false из version.json; null — поля нет, оно не boolean или файл не JSON (ничего не меняем). */
    fun parse(versionJson: String?): Boolean? {
        val json = try {
            JSONObject(versionJson ?: return null)
        } catch (e: JSONException) {
            return null
        }
        return json.opt("smasDisabled") as? Boolean
    }
}

/** Ссылка на добровольную поддержку: удалённая (если годная) или [UpdateConfig.DEFAULT_DONATE_URL]. */
object DonateLink {
    /** Необязательное поле "donateUrl": непустая https-ссылка с хостом, без логина/пароля, иначе null. */
    fun parse(versionJson: String?): String? {
        val json = try {
            JSONObject(versionJson ?: return null)
        } catch (e: JSONException) {
            return null
        }
        val raw = (json.opt("donateUrl") as? String)?.trim().orEmpty()
        if (raw.isEmpty() || !raw.startsWith("https://")) return null
        val uri = try {
            URI(raw)
        } catch (e: URISyntaxException) {
            return null
        }
        if (uri.host.isNullOrEmpty() || uri.rawUserInfo != null || raw.any { it.isWhitespace() }) return null
        return raw
    }

    /**
     * Итоговая ссылка: из version.json, если она там есть и начинается с https://. Явно пустое поле
     * ("donateUrl": "" или из пробелов) — сайт отключил поддержку: null, раздел «Поддержать проект» скрывается.
     * Нет поля, негодная ссылка или ответ не JSON — ссылка по умолчанию.
     */
    fun resolve(versionJson: String?): String? {
        if (isSwitchedOff(versionJson)) return null
        return parse(versionJson) ?: UpdateConfig.DEFAULT_DONATE_URL
    }

    private fun isSwitchedOff(versionJson: String?): Boolean {
        val json = try {
            JSONObject(versionJson ?: return false)
        } catch (e: JSONException) {
            return false
        }
        val raw = json.opt("donateUrl")
        return raw is String && raw.isBlank()
    }
}

/**
 * Разбор version.json. Всё неожиданное (не JSON, нет полей, ссылка не https .apk в /kai/appk/ на
 * khalen-k.com, sha256 не из 64 hex, certSha256 не совпадает с сертификатом CN=Khalen K) → null.
 */
object UpdateManifestParser {
    private val VERSION_NAME = SafeRegex("[0-9A-Za-z.\\-]{1,32}")
    private val SHA256_HEX = SafeRegex("[0-9a-fA-F]{64}")
    const val MAX_CHANGELOG = 300

    fun isSha256(text: String): Boolean = SHA256_HEX.regex.matches(text)

    fun parse(text: String): UpdateInfo? {
        val json = try {
            JSONObject(text)
        } catch (e: JSONException) {
            return null
        }
        val versionCode = when (val code = json.opt("versionCode")) {
            is Int -> code
            is Long -> code.takeIf { it in 1..Int.MAX_VALUE }?.toInt()
            else -> null
        } ?: return null
        if (versionCode <= 0) return null
        val versionName = json.optString("versionName").trim()
        if (!VERSION_NAME.regex.matches(versionName)) return null
        val apkUrl = json.optString("apkUrl").trim()
        if (!isTrustedApkLink(apkUrl)) return null
        val sha256 = when (val value = json.opt("sha256")) {
            null, JSONObject.NULL -> null
            is String -> value.trim().takeIf { it.isNotEmpty() }?.let { if (isSha256(it)) it.lowercase() else return null }
            else -> return null
        }
        // необязательное поле: если указано, обязано совпадать с сертификатом разработчика
        when (val cert = json.opt("certSha256")) {
            null, JSONObject.NULL -> Unit
            is String -> if (!cert.trim().replace(":", "").equals(UpdateConfig.DEVELOPER_CERT_SHA256, ignoreCase = true)) return null
            else -> return null
        }
        val changelog = json.optString("changelog").trim().take(MAX_CHANGELOG)
        return UpdateInfo(versionCode, versionName, changelog, apkUrl, sha256)
    }

    /** `serviceStatus` читается отдельно: остановка работает, даже если предложение обновления в файле негодное. */
    fun parseService(text: String): ServiceManifest? {
        val json = try {
            JSONObject(text)
        } catch (e: JSONException) {
            return null
        }
        val status = (json.opt("serviceStatus") as? String)?.trim()?.lowercase()?.takeIf { it.isNotEmpty() }
        return ServiceManifest(status)
    }

    fun isTrustedApkLink(link: String): Boolean {
        val uri = try {
            URI(link)
        } catch (e: URISyntaxException) {
            return false
        }
        val path = uri.path?.lowercase() ?: return false
        return uri.scheme.equals("https", ignoreCase = true) &&
            uri.host?.lowercase() in UpdateConfig.ALLOWED_HOSTS &&
            uri.userInfo == null &&
            (uri.port == -1 || uri.port == 443) &&
            uri.rawQuery == null &&
            path.startsWith(UpdateConfig.APK_PATH_PREFIX) &&
            !path.contains("..") &&
            path.endsWith(".apk")
    }
}

/** Проверка целостности APK. */
object ApkIntegrity {
    enum class Verdict { MATCH, MISMATCH, NOT_PROVIDED }

    fun sha256Hex(input: InputStream): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val read = input.read(buffer)
            if (read < 0) break
            digest.update(buffer, 0, read)
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    fun sha256Hex(file: File): String = file.inputStream().use(::sha256Hex)

    fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    fun verdict(actualHex: String, expectedHex: String?): Verdict = when {
        expectedHex.isNullOrBlank() -> Verdict.NOT_PROVIDED
        UpdateManifestParser.isSha256(expectedHex.trim()) && actualHex.equals(expectedHex.trim(), ignoreCase = true) -> Verdict.MATCH
        else -> Verdict.MISMATCH
    }

    /** Подписан ли архив сертификатом разработчика CN=Khalen K (и только им). */
    fun signedByDeveloper(certSha256s: Set<String>): Boolean =
        certSha256s.isNotEmpty() && certSha256s.all { it.equals(UpdateConfig.DEVELOPER_CERT_SHA256, ignoreCase = true) }
}
