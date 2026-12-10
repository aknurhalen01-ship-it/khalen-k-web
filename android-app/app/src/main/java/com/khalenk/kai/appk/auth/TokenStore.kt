package com.khalenk.kai.appk.auth

import android.content.Context
import android.content.SharedPreferences
import android.util.Log
import androidx.security.crypto.EncryptedSharedPreferences
import java.io.IOException
import java.security.GeneralSecurityException
import androidx.security.crypto.MasterKey

/**
 * Секрет K-Ai APPK — только личный ключ Google AI Studio пользователя (если он его подключил).
 * Хранится в EncryptedSharedPreferences (AES-256, ключ в Android Keystore) и никогда не уходит на khalen-k.com.
 * С v1.0.3 входа через Google нет: остатки OAuth-токенов прежних версий стираются [purgeLegacyOAuth].
 */
class TokenStore(private val prefs: SharedPreferences) {

    fun apiKey(): String? = prefs.getString(KEY_API_KEY, null)?.let(ApiKeys::normalize)

    /** Сохраняет ключ после мягкой проверки ([ApiKeys.normalize]); false — не похоже на ключ Google API. */
    fun saveApiKey(key: String): Boolean {
        val k = ApiKeys.normalize(key) ?: return false
        prefs.edit().putString(KEY_API_KEY, k).apply()
        return true
    }

    fun removeApiKey() {
        prefs.edit().remove(KEY_API_KEY).apply()
    }

    /** Токен, срок и e-mail входа через Google из v1.0.0–v1.0.2 больше не нужны — стираются при запуске. */
    fun purgeLegacyOAuth() {
        if (LEGACY_KEYS.none(prefs::contains)) return
        val e = prefs.edit()
        LEGACY_KEYS.forEach { e.remove(it) }
        e.apply()
    }

    companion object {
        private const val FILE = "kai_secure"
        private const val KEY_API_KEY = "ai_studio_api_key"
        private val LEGACY_KEYS = listOf("oauth_access_token", "oauth_expires_at", "oauth_email")

        /**
         * Зашифрованные настройки. Если файл не расшифровывается (ключ Keystore утерян после восстановления
         * устройства), он удаляется и создаётся заново: личный ключ пропадает, работает общий бесплатный.
         */
        fun encryptedPrefs(context: Context, file: String = FILE): SharedPreferences = try {
            open(context, file)
        } catch (e: GeneralSecurityException) {
            Log.w("TokenStore", "Шифрованное хранилище $file пересоздано", e)
            context.deleteSharedPreferences(file)
            open(context, file)
        } catch (e: IOException) {
            Log.w("TokenStore", "Шифрованное хранилище $file пересоздано", e)
            context.deleteSharedPreferences(file)
            open(context, file)
        }

        private fun open(context: Context, file: String): SharedPreferences {
            val masterKey = MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build()
            return EncryptedSharedPreferences.create(
                context,
                file,
                masterKey,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
            )
        }
    }
}
