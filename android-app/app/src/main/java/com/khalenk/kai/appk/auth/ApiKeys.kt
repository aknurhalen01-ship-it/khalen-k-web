package com.khalenk.kai.appk.auth

import com.khalenk.kai.appk.util.SafeRegex
import org.json.JSONException
import org.json.JSONObject

/**
 * Мягкая проверка ключей Google API (v1.0.3). Принимаются оба актуальных формата Google AI Studio:
 * классический `AIza…` и новый `AQ.…`. Длина после очистки — от [MIN_LEN] до [MAX_LEN] символов,
 * без жёсткой привязки к 39 символам. Пробелы и переносы строк по краям и внутри (частая ошибка при
 * копировании с телефона) удаляются автоматически, как и обрамляющие кавычки и угловые скобки.
 */
object ApiKeys {
    const val MIN_LEN = 30
    const val MAX_LEN = 80
    val PREFIXES = listOf("AIza", "AQ.")

    private val ALLOWED = SafeRegex("[0-9A-Za-z._\\-]+")
    private val WRAPPERS = charArrayOf('"', '\'', '<', '>', '«', '»', '`')

    /** Ключ после очистки или null, если это не похоже на ключ Google API. */
    fun normalize(raw: String?): String? {
        if (raw == null) return null
        val k = raw.trim().trim(*WRAPPERS).filterNot { it.isWhitespace() }
        return k.takeIf(::isValid)
    }

    /** Ключ уже очищен и подходит под правило: префикс AIza / AQ., длина 30–80, только [0-9A-Za-z._-]. */
    fun isValid(key: String): Boolean =
        key.length in MIN_LEN..MAX_LEN && PREFIXES.any { key.startsWith(it) } && ALLOWED.regex.matches(key)

    private val FIND = SafeRegex("(?:AIza|AQ\\.)[0-9A-Za-z._\\-]{${MIN_LEN - 4},${MAX_LEN - 3}}")

    /** Первый ключ в произвольном тексте (буфер обмена после aistudio.google.com/apikey) или null. */
    fun extract(text: CharSequence?): String? {
        if (text.isNullOrEmpty()) return null
        return FIND.regex.findAll(text).map { it.value }.firstNotNullOfOrNull(::normalize)
    }
}

/** Что сказал version.json про общий бесплатный ключ. */
sealed interface PublicKeyField {
    /** Поля нет (или файл не прочитан) — ничего не меняем, используем последнее известное значение. */
    data object Absent : PublicKeyField

    /** Поле есть, но пустое / null — разработчик отключил общий ключ. */
    data object Disabled : PublicKeyField

    data class Key(val key: String) : PublicKeyField

    companion object {
        /** Разбор необязательного поля "publicApiKey". Негодный формат считается отсутствием поля. */
        fun parse(versionJson: String?): PublicKeyField {
            val json = try {
                JSONObject(versionJson ?: return Absent)
            } catch (e: JSONException) {
                return Absent
            }
            if (!json.has("publicApiKey")) return Absent
            return when (val v = json.opt("publicApiKey")) {
                null, JSONObject.NULL -> Disabled
                is String -> if (v.isBlank()) Disabled else ApiKeys.normalize(v)?.let(::Key) ?: Absent
                else -> Absent
            }
        }
    }
}
