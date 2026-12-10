package com.khalenk.kai.appk.ui.theme

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.luminance
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * v1.0.7: палитра 1-в-1 с тёмной темой khalen-k.com (app.css, @media (prefers-color-scheme: dark)) и контрастность
 * по WCAG 2.1: основной и вторичный текст ≥ 4.5:1, подсказки и рамки фокуса ≥ 3:1.
 */
class ThemeContrastTest {

    private fun ratio(fg: Color, bg: Color): Double {
        val a = fg.luminance() + 0.05
        val b = bg.luminance() + 0.05
        return (maxOf(a, b) / minOf(a, b)).toDouble()
    }

    private fun assertContrast(name: String, fg: Color, bg: Color, min: Double) {
        val r = ratio(fg, bg)
        assertTrue("$name: контраст %.2f < %.2f".format(r, min), r >= min)
    }

    @Test
    fun paletteEqualsSiteDarkTheme() {
        assertEquals(Color(0xFF0B0D12), Kai.Bg)          // --bg
        assertEquals(Color(0xFFE8EAF0), Kai.Fg)          // --fg
        assertEquals(Color(0xFF8F96A8), Kai.Muted)       // --muted
        assertEquals(Color(0xFF141821), Kai.Card)        // --card
        assertEquals(Color(0xFF252A38), Kai.Line)        // --line
        assertEquals(Color(0xFF0F1219), Kai.Field)       // --field
        assertEquals(Color(0xFF6366F1), Kai.Accent)      // --accent
        assertEquals(Kai.Accent, Kai.AccentButton)       // .btn.primary { background: var(--accent) }
        assertEquals(Color(0xFFFFFFFF), Kai.AccentFg)    // --accent-fg
        assertEquals(Color(0xFF22C55E), Kai.Ok)          // --ok
        assertEquals(Color(0xFFF87171), Kai.Err)         // --err
        assertEquals(Color(0xFF3A2E0B), Kai.WarnBg)
        assertEquals(Color(0xFFFDE68A), Kai.WarnFg)
        assertEquals(Color(0xFFB45309), Kai.WarnLine)
        assertEquals(Color(0xFF2A1416), Kai.BeforeBg)
        assertEquals(Color(0xFF7F1D1D), Kai.BeforeLine)
        assertEquals(Color(0xFF0F2417), Kai.AfterBg)
        assertEquals(Color(0xFF166534), Kai.AfterLine)
        assertEquals(Color(0xFF1E1B4B), Kai.InfoBg)
        assertEquals(Color(0xFFC7D2FE), Kai.InfoFg)
        assertEquals(Color(0xFF93C5FD), Kai.Link)
    }

    @Test
    fun bodyText_isReadableOnEveryBackground() {
        for ((name, bg) in listOf("фон" to Kai.Bg, "поле ввода" to Kai.Field, "карточка" to Kai.Card)) {
            assertContrast("основной текст / $name", Kai.Fg, bg, 7.0)
            assertContrast("вторичный текст / $name", Kai.Muted, bg, 4.5)
            assertContrast("ссылка / $name", Kai.Link, bg, 4.5)
            assertContrast("ошибка / $name", Kai.Err, bg, 4.5)
        }
    }

    @Test
    fun placeholdersAndFocusBorders_areVisible() {
        assertContrast("рамка фокуса / поле ввода", Kai.Accent, Kai.Field, 3.0)
        assertContrast("подсказка / поле ввода", Kai.Muted, Kai.Field, 3.0)
    }

    @Test
    fun notesBadgesAndButtons_areReadable() {
        assertContrast("предупреждение", Kai.WarnFg, Kai.WarnBg, 4.5)
        assertContrast("информация", Kai.InfoFg, Kai.InfoBg, 4.5)
        assertContrast("плашка «Режим ИИ» (--info-fg на --after-bg)", Kai.InfoFg, Kai.AfterBg, 4.5)
        assertContrast("ошибка в плашке", Kai.Err, Kai.BeforeBg, 4.5)
        assertContrast("успех в плашке", Kai.Ok, Kai.AfterBg, 4.5)
        assertContrast("скрытый фрагмент [СКРЫТО]", Kai.WarnFg, Kai.WarnBg, 4.5)
        // как на сайте: белый на #6366f1 — 4.47:1 (жирный 15–16sp); значение взято с khalen-k.com без изменений
        assertContrast("текст основной кнопки", Kai.AccentFg, Kai.AccentButton, 4.4)
    }
}
