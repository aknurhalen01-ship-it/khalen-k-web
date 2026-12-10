package com.khalenk.kai.appk.auth

import android.content.SharedPreferences
import com.khalenk.kai.appk.ai.Credential

/** Где взять ключ запроса к Gemini (интерфейс — для тестов ViewModel). */
fun interface CredentialSource {
    suspend fun credential(): Credential?
}

/** Несекретные настройки интерфейса (язык, принятие условий, последнее известное значение общего ключа). */
class UiPrefs(private val prefs: SharedPreferences) {
    var lang: String
        get() = prefs.getString(KEY_LANG, null)?.takeIf { it in LANGS } ?: "ru"
        set(value) { prefs.edit().putString(KEY_LANG, value.takeIf { it in LANGS } ?: "ru").apply() }

    var termsAccepted: Boolean
        get() = prefs.getBoolean(KEY_TERMS, false)
        set(value) { prefs.edit().putBoolean(KEY_TERMS, value).apply() }

    /**
     * Общий ключ из последнего прочитанного version.json: [PublicKeyField.Absent] — сайт ещё ни разу не
     * сообщал (берётся встроенный резервный ключ), [PublicKeyField.Disabled] — разработчик отключил общий ключ.
     */
    var publicKey: PublicKeyField
        get() = when {
            !prefs.contains(KEY_PUBLIC) -> PublicKeyField.Absent
            else -> prefs.getString(KEY_PUBLIC, "").orEmpty().let { v -> ApiKeys.normalize(v)?.let(PublicKeyField::Key) ?: PublicKeyField.Disabled }
        }
        set(value) {
            when (value) {
                PublicKeyField.Absent -> Unit
                PublicKeyField.Disabled -> prefs.edit().putString(KEY_PUBLIC, "").apply()
                is PublicKeyField.Key -> prefs.edit().putString(KEY_PUBLIC, value.key).apply()
            }
        }

    /** «Иски в СМАС на доработке» из последнего version.json; до первого ответа сайта — true. */
    var smasDisabled: Boolean
        get() = prefs.getBoolean(KEY_SMAS, com.khalenk.kai.appk.update.SmasFlag.DEFAULT)
        set(value) { prefs.edit().putBoolean(KEY_SMAS, value).apply() }

    /** Ключи прежних версий (выбор «OAuth или ключ») больше не используются. */
    fun purgeLegacy() {
        if (prefs.contains(KEY_PREFER_KEY_LEGACY)) prefs.edit().remove(KEY_PREFER_KEY_LEGACY).apply()
    }

    companion object {
        const val FILE = "kai_ui"
        val LANGS = listOf("kk", "ru", "en")
        private const val KEY_LANG = "lang"
        private const val KEY_TERMS = "terms_accepted_v1"
        private const val KEY_PUBLIC = "public_api_key"
        private const val KEY_SMAS = "smas_disabled"
        private const val KEY_PREFER_KEY_LEGACY = "prefer_api_key"
    }
}

/** Откуда сейчас берётся доступ к Gemini — для профиля и текста ошибок. */
enum class KeySource { PERSONAL, SHARED, NONE }

/**
 * Приоритет ключей (v1.0.3, без входа через Google):
 *  1. личный ключ Google AI Studio из «Профиля» (EncryptedSharedPreferences);
 *  2. общий бесплатный ключ "publicApiKey" из https://khalen-k.com/kai/appk/version.json (последнее значение);
 *  3. встроенный резервный ключ сборки — только пока сайт ни разу не ответил (нет сети при первом запуске).
 * Если разработчик отключил общий ключ на сервере (пустое поле), резервный ключ тоже не используется.
 */
class CredentialProvider(
    private val personalKey: () -> String?,
    private val remoteKey: () -> PublicKeyField,
    private val fallbackKey: String,
) : CredentialSource {

    fun source(): KeySource = when (val c = resolve()) {
        null -> KeySource.NONE
        else -> if (c.shared) KeySource.SHARED else KeySource.PERSONAL
    }

    fun resolve(): Credential.ApiKey? {
        personalKey()?.let(ApiKeys::normalize)?.let { return Credential.ApiKey(it, shared = false) }
        return when (val r = remoteKey()) {
            is PublicKeyField.Key -> Credential.ApiKey(r.key, shared = true)
            PublicKeyField.Disabled -> null
            PublicKeyField.Absent -> ApiKeys.normalize(fallbackKey)?.let { Credential.ApiKey(it, shared = true) }
        }
    }

    override suspend fun credential(): Credential? = resolve()
}
