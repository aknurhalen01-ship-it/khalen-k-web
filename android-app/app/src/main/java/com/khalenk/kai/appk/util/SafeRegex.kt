package com.khalenk.kai.appk.util

import java.util.regex.Matcher
import java.util.regex.Pattern

/**
 * Регулярные выражения, работающие ОДИНАКОВО на Android (движок ICU4C) и на настольной JVM (unit-тесты).
 *
 * История:
 *  • v1.0.4 — выражения шреддера компилировались в статическом инициализаторе object PiiShredder; ошибка
 *    компиляции на Android превращалась в ExceptionInInitializerError (вылет на Samsung, Android 12);
 *  • v1.0.5 — компиляция стала ленивой и безопасной, но одно выражение ICU всё равно не принимал:
 *    правило кадастровых номеров содержало «[:\-]…[\d:]» — в ICU «[:» в начале класса символов открывает
 *    POSIX-свойство вида [:alpha:] (U_REGEX_PROPERTY_SYNTAX), а Java считает это обычным двоеточием.
 *    Ошибка ловилась, очистка целиком отменялась → предпросмотр пустой («автоочистка не работает»).
 *
 * Решение v1.0.6 — [Rx.portable]: перед компиляцией выражение переводится в форму без расхождений движков:
 *  • флаг UNICODE_CHARACTER_CLASS не используется вовсе (Android его не принимает);
 *  • \w \W \d \D \s \S \b \B заменяются явными Unicode-классами (\p{L}, \p{Nd}, список пробельных символов) —
 *    на JVM без флага они были бы только ASCII, в ICU — Unicode; после замены поведение одинаковое;
 *  • «:» сразу после «[» или «[^» экранируется («[\:»), чтобы ICU не принял его за POSIX-свойство.
 * Проверка настоящим ICU: tools/icu-regex-check.ps1 (системная библиотека Windows icu.dll).
 */
object Rx {

    /** Все флаги, которые принимает Pattern.compile на Android. */
    const val ANDROID_FLAGS: Int = Pattern.CASE_INSENSITIVE or Pattern.MULTILINE or Pattern.DOTALL or
        Pattern.UNICODE_CASE or Pattern.UNIX_LINES or Pattern.LITERAL or Pattern.COMMENTS

    /** Без учёта регистра для любых алфавитов. */
    const val CI: Int = Pattern.CASE_INSENSITIVE or Pattern.UNICODE_CASE

    /** Символ слова (как \w в ICU и Python 3): буквы, диакритика, десятичные цифры, соединители («_»). */
    const val WORD_SET = """\p{L}\p{M}\p{Nd}\p{Pc}"""

    /** Пробельные символы Unicode (как \s в ICU и Python 3), включая неразрывный пробел из PDF и мессенджеров. */
    const val SPACE_SET = """\t\n\x0B\f\r \u0085   -     　"""

    private const val WORD = "[$WORD_SET]"
    private const val NOT_WORD = "[^$WORD_SET]"
    private const val BOUNDARY = "(?:(?<=$WORD)(?!$WORD)|(?<!$WORD)(?=$WORD))"
    private const val NOT_BOUNDARY = "(?:(?<=$WORD)(?=$WORD)|(?<!$WORD)(?!$WORD))"

    /** Оставляет только флаги, которые принимает Android. */
    fun supported(flags: Int): Int = flags and ANDROID_FLAGS

    /**
     * Переносимая форма выражения (см. описание объекта). Экранирования, \Q…\E, \p{…}, \x{…}, \uXXXX и
     * классы символов разбираются явно. \W, \D, \S внутри класса символов не поддерживаются (их нельзя
     * выразить объединением одинаково в Java и ICU) — такое выражение отклоняется, его нужно переписать
     * положительным классом (например, [^\W\d_] → [\p{L}]).
     */
    fun portable(src: String): String {
        val out = StringBuilder(src.length + 32)
        var i = 0
        var inClass = false
        while (i < src.length) {
            val c = src[i]
            if (c == '\\' && i + 1 < src.length) {
                val d = src[i + 1]
                when {
                    d == 'Q' -> {
                        val end = src.indexOf("\\E", i + 2)
                        val stop = if (end < 0) src.length else end + 2
                        out.append(src, i, stop)
                        i = stop
                    }
                    (d == 'p' || d == 'P' || d == 'x' || d == 'N') && src.getOrNull(i + 2) == '{' -> {
                        val end = src.indexOf('}', i + 3)
                        require(end > 0) { "незакрытое \\$d{ в позиции $i" }
                        out.append(src, i, end + 1)
                        i = end + 1
                    }
                    d == 'u' && i + 6 <= src.length && src.substring(i + 2, i + 6).all { it.isLetterOrDigit() } -> {
                        out.append(src, i, i + 6)
                        i += 6
                    }
                    else -> {
                        val repl = if (inClass) {
                            when (d) {
                                'w' -> WORD_SET
                                'd' -> """\p{Nd}"""
                                's' -> SPACE_SET
                                'W', 'D', 'S' -> throw IllegalArgumentException("\\$d внутри класса символов в позиции $i")
                                else -> null
                            }
                        } else {
                            when (d) {
                                'w' -> WORD
                                'W' -> NOT_WORD
                                'd' -> """\p{Nd}"""
                                'D' -> """\P{Nd}"""
                                's' -> "[$SPACE_SET]"
                                'S' -> "[^$SPACE_SET]"
                                'b' -> BOUNDARY
                                'B' -> NOT_BOUNDARY
                                else -> null
                            }
                        }
                        if (repl != null) out.append(repl) else out.append(c).append(d)
                        i += 2
                    }
                }
                continue
            }
            if (inClass) {
                if (c == ']') inClass = false
                out.append(c)
                i++
                continue
            }
            if (c == '[') {
                inClass = true
                out.append(c)
                i++
                if (src.getOrNull(i) == '^') {
                    out.append('^')
                    i++
                }
                when (src.getOrNull(i)) {
                    ':' -> {
                        out.append("\\:")
                        i++
                    }
                    ']' -> {
                        out.append("\\]")
                        i++
                    }
                }
                continue
            }
            out.append(c)
            i++
        }
        return out.toString()
    }
}

/** Выражение не скомпилировалось: обычное исключение (не Error), его ловят вызывающие и показывают понятную ошибку. */
class RegexUnavailableException(source: String, cause: Throwable) :
    IllegalStateException("Регулярное выражение не скомпилировалось: ${source.take(120)}", cause)

/**
 * Регулярное выражение с ленивой безопасной компиляцией в переносимой форме [Rx.portable].
 *
 * Создание объекта ничего не компилирует и не бросает исключений, поэтому статическая инициализация
 * object-классов (PiiShredder, ScopeFilter, Masking, ResultFinalizer) не может закончиться
 * ExceptionInInitializerError. Ошибка компиляции запоминается и при каждом обращении бросается как
 * [RegexUnavailableException] — правило с ошибкой никогда не пропускается молча; кроме того, все выражения
 * проверяются unit-тестами и настоящим движком ICU до выпуска.
 */
class SafeRegex(val source: String, flags: Int = 0) {

    /** Флаги после фильтрации: только допустимые на Android. */
    val flags: Int = Rx.supported(flags)

    private val compiled: Any by lazy(LazyThreadSafetyMode.SYNCHRONIZED) {
        try {
            Pattern.compile(Rx.portable(source), this.flags)
        } catch (e: RuntimeException) {
            e
        } catch (e: StackOverflowError) {
            e
        }
    }

    /** Ошибка компиляции или null, если выражение исправно (для тестов и диагностики). */
    fun error(): Throwable? = compiled as? Throwable

    /** Скомпилированный шаблон; при ошибке компиляции — [RegexUnavailableException]. */
    val pattern: Pattern
        get() = when (val c = compiled) {
            is Pattern -> c
            else -> throw RegexUnavailableException(source, c as Throwable)
        }

    /** Выражение в том виде, в каком оно компилируется (после [Rx.portable]). */
    val compiledSource: String get() = pattern.pattern()

    /** То же выражение как kotlin.text.Regex (создаётся один раз). */
    val regex: Regex by lazy(LazyThreadSafetyMode.SYNCHRONIZED) { pattern.toRegex() }

    fun matcher(input: CharSequence): Matcher = pattern.matcher(input)

    override fun toString(): String = source
}
