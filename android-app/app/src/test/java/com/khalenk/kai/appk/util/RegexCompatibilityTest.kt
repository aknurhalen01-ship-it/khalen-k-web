package com.khalenk.kai.appk.util

import com.khalenk.kai.appk.ai.ResultFinalizer
import com.khalenk.kai.appk.pii.Masking
import com.khalenk.kai.appk.pii.PiiShredder
import java.util.regex.Pattern
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * v1.0.5: все регулярные выражения шреддера (PiiShredder), ручной доочистки (Masking)
 * и постобработки (ResultFinalizer) компилируются без исключений и совместимы с Android (ICU4C):
 *  • только флаги, которые принимает Pattern.compile на Android (без UNICODE_CHARACTER_CLASS и CANON_EQ —
 *    именно UNICODE_CHARACTER_CLASS давал IllegalArgumentException → ExceptionInInitializerError в v1.0.4);
 *  • никаких неэкранированных литеральных { и } и вложенных/операционных конструкций в классах символов.
 */
class RegexCompatibilityTest {

    private fun all(): Map<String, List<SafeRegex>> = linkedMapOf(
        "PiiShredder" to PiiShredder.allPatterns(),
        "Masking" to Masking.allPatterns(),
        "ResultFinalizer" to ResultFinalizer.allPatterns(),
    )

    @Test
    fun everyPattern_compilesWithoutException() {
        var n = 0
        for ((owner, list) in all()) {
            assertTrue("$owner: нет выражений", list.isNotEmpty())
            for (rx in list) {
                assertNull("$owner: ${rx.source.take(120)}", rx.error())
                assertNotNull(rx.pattern)
                n++
            }
        }
        assertTrue("проверено слишком мало выражений: $n", n > 70)
    }

    @Test
    fun everyPattern_compilesWithAndroidFlagsOnly() {
        for ((owner, list) in all()) {
            for (rx in list) {
                val extra = rx.flags and Rx.ANDROID_FLAGS.inv()
                assertEquals("$owner: недопустимые флаги у ${rx.source.take(80)}", 0, extra)
                assertEquals(0, rx.flags and Pattern.UNICODE_CHARACTER_CLASS)
                // Как на Android: переносимая форма компилируется только с флагами Android
                try {
                    Pattern.compile(rx.compiledSource, rx.flags and Rx.ANDROID_FLAGS)
                } catch (e: IllegalArgumentException) {
                    fail("$owner: не компилируется с флагами Android: ${rx.source.take(120)} — ${e.message}")
                }
            }
        }
    }

    @Test
    fun everyPattern_passesIcuSyntaxCheck() {
        for ((owner, list) in all()) {
            for (rx in list) {
                val problems = IcuSyntax.problems(rx.compiledSource)
                assertTrue("$owner: ${rx.source.take(160)} → $problems", problems.isEmpty())
            }
        }
    }

    @Test
    fun unsupportedFlags_areFilteredOut() {
        assertEquals(0, Rx.ANDROID_FLAGS and Pattern.UNICODE_CHARACTER_CLASS)
        assertEquals(0, Rx.ANDROID_FLAGS and Pattern.CANON_EQ)
        val rx = SafeRegex("\\w+", Pattern.CANON_EQ or Pattern.CASE_INSENSITIVE)
        assertEquals(0, rx.flags and Pattern.CANON_EQ)
        assertNull(rx.error())
    }

    @Test
    fun brokenPattern_doesNotThrowOnCreation_andFailsAsCatchableException() {
        val broken = SafeRegex("(незакрытая скобка")
        assertNotNull(broken.error())
        try {
            broken.matcher("текст")
            fail("ожидалась ошибка компиляции")
        } catch (e: RegexUnavailableException) {
            assertTrue(e is Exception)
            assertTrue(e.cause is IllegalArgumentException)
        }
    }

    @Test
    fun objectsInitialize_andStillUnderstandCyrillic() {
        val r = PiiShredder.clean("Заявитель Ахметов Ерлан Серикович, ИИН 900101300123, тел. +7 701 123 45 67", "Ахметов Ерлан")
        assertFalse(r.text, r.text.contains("900101300123"))
        assertFalse(r.text, r.text.contains("Ахметов"))
        assertTrue(ResultFinalizer.isCriminal("Уголовный кодекс Республики Казахстан"))
        assertEquals(listOf("Ответ", " ", "акимата"), Masking.tokenize("Ответ акимата"))
        assertTrue(Masking.isLabel(PiiShredder.FIO))
    }

    /** Переносимая форма: \w, \b, \d, \s — Unicode без флага; «[:» экранируется (в ICU это POSIX-свойство). */
    @Test
    fun portableForm_isUnicodeWithoutFlag_andEscapesPosixColon() {
        assertTrue(SafeRegex("""\bУголовн\w*\s+кодекс\b""", Rx.CI).matcher("см. Уголовный\u00A0кодекс РК").find())
        assertFalse(SafeRegex("""\bкодекс\b""").matcher("кодексы").find())
        assertTrue(SafeRegex("""^\d{2}$""").matcher("٣٤").find())
        assertEquals("""[\:\-]""", Rx.portable("""[:\-]"""))
        assertEquals("""[^\:]""", Rx.portable("""[^:]"""))
        assertEquals("""\Q[:\w\E""", Rx.portable("""\Q[:\w\E"""))
        assertTrue(SafeRegex("""[:\-]\d[\d:]""").matcher(":1:").find())
        assertNotNull(SafeRegex("""[^\W\d_]""").error())
    }

    /** Причина поломки автоочистки v1.0.5: кадастровое правило с «[:» больше не ломает очистку. */
    @Test
    fun cadastreRule_isIcuSafe_andCleaningWorks() {
        val r = PiiShredder.clean("Кадастровый номер 21:320:045:123, участок 21-320-045-124")
        assertFalse(r.text, r.text.contains("21:320:045:123"))
        assertFalse(r.text, r.text.contains("21-320-045-124"))
        for (rx in PiiShredder.allPatterns()) assertFalse(rx.compiledSource, rx.compiledSource.contains("[:"))
    }

    @Test
    fun syntaxChecker_catchesIcuProblems() {
        assertTrue(IcuSyntax.problems("a{").isNotEmpty())
        assertTrue(IcuSyntax.problems("x}").isNotEmpty())
        assertTrue(IcuSyntax.problems("[{]").isNotEmpty())
        assertTrue(IcuSyntax.problems("[a[b]]").isNotEmpty())
        assertTrue(IcuSyntax.problems("[a--b]").isNotEmpty())
        assertTrue(IcuSyntax.problems("[a&&b]").isNotEmpty())
        assertTrue(IcuSyntax.problems("({1,2})").isNotEmpty())
        assertTrue(IcuSyntax.problems("[:\\-]").isNotEmpty())
        assertEquals(emptyList<String>(), IcuSyntax.problems("""\p{L}{0,6}\{\}[\{\}\-]\Q{}[\E\d{2,}x{3}"""))
    }
}

/** Упрощённая проверка синтаксиса на строгость ICU4C (движок Android) поверх успешной компиляции на JVM. */
internal object IcuSyntax {

    private val QUANT = Regex("""\{\d+(?:,\d*)?}""")

    fun problems(src: String): List<String> {
        val out = ArrayList<String>()
        var i = 0
        var inClass = false
        var prevAtom = false // перед { стоит то, к чему применим квантификатор
        while (i < src.length) {
            val c = src[i]
            when {
                c == '\\' && i + 1 < src.length -> {
                    val n = src[i + 1]
                    if (n == 'Q') {
                        val end = src.indexOf("\\E", i + 2)
                        i = if (end < 0) src.length else end + 2
                        prevAtom = true
                        continue
                    }
                    if (n in "pPNx" && i + 2 < src.length && src[i + 2] == '{') {
                        val end = src.indexOf('}', i + 3)
                        if (end < 0) out.add("незакрытое \\$n{ в позиции $i")
                        i = if (end < 0) src.length else end + 1
                    } else {
                        i += 2
                    }
                    prevAtom = true
                    continue
                }
                inClass -> {
                    when {
                        c == ']' -> { inClass = false; prevAtom = true }
                        c == '[' -> out.add("вложенный [ в классе символов, позиция $i")
                        c == '{' || c == '}' -> out.add("неэкранированная $c в классе символов, позиция $i")
                        c == '-' && src.getOrNull(i + 1) == '-' -> out.add("-- в классе символов (в ICU — вычитание множеств), позиция $i")
                        c == '&' && src.getOrNull(i + 1) == '&' -> out.add("&& в классе символов, позиция $i")
                    }
                    i++
                    continue
                }
                c == '[' -> {
                    inClass = true
                    i++
                    if (src.getOrNull(i) == '^') i++
                    if (src.getOrNull(i) == ':') out.add("«[:» в позиции $i: в ICU это POSIX-свойство [:name:]")
                    if (src.getOrNull(i) == ']') i++ // ] сразу после [ — литерал
                    continue
                }
                c == '{' -> {
                    val m = QUANT.find(src, i)?.takeIf { it.range.first == i }
                    if (m == null) {
                        out.add("неэкранированная { (не квантификатор) в позиции $i")
                        i++
                    } else {
                        if (!prevAtom) out.add("квантификатор ${m.value} без выражения в позиции $i")
                        i += m.value.length
                    }
                    prevAtom = false
                    continue
                }
                c == '}' -> out.add("неэкранированная } в позиции $i")
            }
            prevAtom = c != '(' && c != '|'
            i++
        }
        if (inClass) out.add("незакрытый класс символов")
        return out
    }
}
