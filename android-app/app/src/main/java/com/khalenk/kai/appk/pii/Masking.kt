package com.khalenk.kai.appk.pii

import com.khalenk.kai.appk.util.Rx
import com.khalenk.kai.appk.util.SafeRegex
import java.util.regex.Pattern

/**
 * Ручная доочистка предпросмотра (перенос логики app.js khalen-k.com):
 * «Скрывать касанием» (слово → [СКРЫТО]), «Скрыть выделенное», «Скрыть фразу везде».
 */
object Masking {
    const val MASK = "[СКРЫТО]"

    // метка · слово (с внутренними . - / @ и т.п.: e-mail, номера, «12/3») · пробелы · любой другой символ
    private val TOKEN = SafeRegex(
        """\[[^\]\n]{1,40}\]|[\p{L}\p{N}]+(?:[@._\-/№+'’][\p{L}\p{N}]+)*|\s+|\S""",
    )
    private val LABEL = SafeRegex("""^\[[^\]\n]{1,40}\]$""")

    /** Постоянные выражения (для проверки компиляции в тестах). */
    internal fun allPatterns(): List<SafeRegex> = listOf(TOKEN, LABEL)

    fun tokenize(text: String): List<String> {
        val m = TOKEN.matcher(text)
        val out = ArrayList<String>()
        while (m.find()) out.add(m.group())
        return out
    }

    fun isLabel(token: String): Boolean = LABEL.matcher(token).matches()

    fun isWord(token: String): Boolean = token.isNotEmpty() && Character.isLetterOrDigit(token.codePointAt(0))

    fun isSpace(token: String): Boolean = token.isNotEmpty() && token.isBlank()

    /** Текст из токенов: соседние скрытые слова (через пробелы) превращаются в одну метку [СКРЫТО]. */
    fun tapText(tokens: List<String>, masked: Set<Int>): String {
        val out = StringBuilder()
        var ws = StringBuilder()
        var prevMasked = false
        tokens.forEachIndexed { i, tok ->
            when {
                i in masked -> {
                    if (!prevMasked) out.append(ws).append(MASK)
                    ws = StringBuilder()
                    prevMasked = true
                }
                isSpace(tok) -> ws.append(tok)
                else -> {
                    out.append(ws).append(tok)
                    ws = StringBuilder()
                    prevMasked = false
                }
            }
        }
        return out.append(ws).toString()
    }

    /** Скрыть одно слово касанием (повторное касание возвращает слово). Метки и пробелы не трогаются. */
    fun toggle(tokens: List<String>, masked: Set<Int>, index: Int): Set<Int> {
        val tok = tokens.getOrNull(index) ?: return masked
        if (!isWord(tok) || isLabel(tok)) return masked
        return if (index in masked) masked - index else masked + index
    }

    /** Все вхождения фразы без учёта регистра → [СКРЫТО]. Возвращает новый текст и число замен. */
    fun hidePhrase(text: String, phrase: String): Pair<String, Int> {
        val p = phrase.trim()
        if (p.isEmpty()) return text to 0
        val m = Pattern.compile(Pattern.quote(p), Rx.supported(Rx.CI)).matcher(text)
        var n = 0
        val sb = StringBuffer()
        while (m.find()) {
            n++
            m.appendReplacement(sb, java.util.regex.Matcher.quoteReplacement(MASK))
        }
        m.appendTail(sb)
        return sb.toString() to n
    }

    /** Заменить выделенный фрагмент [start, end) на [СКРЫТО]; пустое или пробельное выделение — без изменений. */
    fun hideRange(text: String, start: Int, end: Int): String? {
        val a = minOf(start, end).coerceIn(0, text.length)
        val b = maxOf(start, end).coerceIn(0, text.length)
        if (b <= a || text.substring(a, b).isBlank()) return null
        return text.substring(0, a) + MASK + text.substring(b)
    }

    /** Сколько меток [СКРЫТО] в тексте (для счётчика ручных правок). */
    fun countMasks(text: String): Int {
        var n = 0
        var i = text.indexOf(MASK)
        while (i >= 0) {
            n++
            i = text.indexOf(MASK, i + MASK.length)
        }
        return n
    }
}
