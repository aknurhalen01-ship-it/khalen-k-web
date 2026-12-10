package com.khalenk.kai.appk.pii

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * v1.0.6: автоочистка максимальной вставки (100 000 символов) завершается за секунды и без переполнения стека.
 * До исправления правило e-mail перебирало длинное слово квадратично (десятки минут), а слияние тысяч меток
 * подряд выражением «(?:…)+» переполняло стек.
 */
class PiiLongInputTest {

    private fun cleanFast(text: String, own: String? = null): PiiShredder.Result {
        val t0 = System.nanoTime()
        val r = PiiShredder.clean(text, own)
        val ms = (System.nanoTime() - t0) / 1_000_000
        assertTrue("очистка ${text.length} символов заняла $ms мс", ms < 60_000)
        return r
    }

    @Test
    fun longSingleWord_isCleanedQuickly() {
        assertEquals("а".repeat(100_000), cleanFast("а".repeat(100_000)).text)
    }

    @Test
    fun thousandsOfAdjacentLabels_doNotOverflowStack() {
        val r = cleanFast("Ахметов Ерлан ".repeat(7_000), "Ахметов Ерлан")
        assertFalse(r.text.contains("Ахметов"))
        assertTrue(r.text.trim() == PiiShredder.FIO)
    }

    @Test
    fun longRealisticText_isCleanedCompletely() {
        val r = cleanFast("Ахметов Ерлан Серикович, ИИН 900101300123, тел. +7 701 123 45 67, ул. Абая, 12, 5\n".repeat(1_100))
        assertFalse(r.text.contains("900101300123"))
        assertFalse(r.text.contains("Ахметов"))
        assertFalse(r.text.contains("123 45 67"))
    }

    @Test
    fun addressNumbers_areAbsorbed_andAdjacentLabelsCollapsed() {
        val r = PiiShredder.clean("Адрес: улица Абая, 12, 5. Ответ акимата.")
        assertFalse(r.text, r.text.contains("12"))
        assertFalse(r.text, r.text.contains("${PiiShredder.ADDR}, ${PiiShredder.ADDR}"))
        assertTrue(r.text, r.text.contains("Ответ акимата."))
    }
}
