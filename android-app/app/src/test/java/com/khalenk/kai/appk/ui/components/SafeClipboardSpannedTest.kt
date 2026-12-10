package com.khalenk.kai.appk.ui.components

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.text.SpannableString
import android.text.Spanned
import android.text.style.StyleSpan
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/**
 * Вылет MIUI: текст из браузера/мессенджера — Spanned с битыми индексами стилей. SafeClipboard
 * превращает его в плоскую строку, не читая стили, и никогда не бросает исключение.
 */
@RunWith(RobolectricTestRunner::class)
class SafeClipboardSpannedTest {

    private val context: Context = ApplicationProvider.getApplicationContext()

    /** Spanned, у которого любой доступ к стилям падает, как на «битых» данных MIUI-клавиатур. */
    private class BrokenSpanned(private val s: String) : Spanned {
        override val length: Int get() = s.length
        override fun get(index: Int): Char = s[index]
        override fun subSequence(startIndex: Int, endIndex: Int): CharSequence = s.subSequence(startIndex, endIndex)
        override fun toString(): String = s
        override fun <T : Any?> getSpans(start: Int, end: Int, type: Class<T>?): Array<T> =
            throw IndexOutOfBoundsException("span 120..9000 вне строки длиной ${s.length}")
        override fun getSpanStart(tag: Any?): Int = 9_000
        override fun getSpanEnd(tag: Any?): Int = -1
        override fun getSpanFlags(tag: Any?): Int = throw IndexOutOfBoundsException("flags")
        override fun nextSpanTransition(start: Int, limit: Int, type: Class<*>?): Int = throw IndexOutOfBoundsException("transition")
    }

    /** CharSequence, который падает уже при чтении символов. */
    private class ExplodingText : CharSequence {
        override val length: Int get() = 10
        override fun get(index: Int): Char = throw IndexOutOfBoundsException("char $index")
        override fun subSequence(startIndex: Int, endIndex: Int): CharSequence = throw IndexOutOfBoundsException()
        override fun toString(): String = throw IllegalStateException("toString")
    }

    @Test
    fun spannedWithBrokenSpanIndices_becomesPlainString() {
        val text = "Ответ акимата <b>№ 123</b>: оснований нет."
        assertEquals(text, SafeClipboard.flatten(BrokenSpanned(text)))
        assertEquals(text, SafeClipboard.plainText(ClipData.Item(BrokenSpanned(text)), context))
    }

    @Test
    fun normalStyledText_losesStylesButKeepsLetters() {
        val styled = SpannableString("Жирный текст из браузера").apply { setSpan(StyleSpan(1), 0, 6, 0) }
        val plain = SafeClipboard.flatten(styled)
        assertEquals("Жирный текст из браузера", plain)
        assertEquals(String::class.java, plain.javaClass)
    }

    @Test
    fun explodingCharSequence_returnsEmptyString_withoutCrash() {
        assertEquals("", SafeClipboard.flatten(ExplodingText()))
        assertEquals("", SafeClipboard.plainText(ClipData.Item(ExplodingText()), context))
    }

    @Test
    fun emptyOrMissingClipboard_returnsEmptyString() {
        val cm = context.getSystemService(ClipboardManager::class.java)
        cm.clearPrimaryClip()
        assertEquals("", SafeClipboard.readPlainText(context))
        assertEquals("", SafeClipboard.readPlainText(null, context))
        assertEquals("", SafeClipboard.plainText(null, context))
        assertEquals("", SafeClipboard.flatten(null))
        assertNull(SafeClipboardManager(context).getText())
    }

    @Test
    fun hugeText_isCutToSafeLimit_andNulCharsRemoved() {
        val huge = "а\u0000".repeat(80_000)
        val plain = SafeClipboard.flatten(huge)
        assertEquals(SafeClipboard.MAX_CHARS / 2, plain.length)
        assertEquals(-1, plain.indexOf('\u0000'))
    }

    @Test
    fun htmlClip_isReadAsPlainText() {
        val cm = context.getSystemService(ClipboardManager::class.java)
        cm.setPrimaryClip(ClipData.newHtmlText("html", "Ответ госоргана: отказать", "<p>Ответ <b>госоргана</b>: отказать</p>"))
        assertEquals("Ответ госоргана: отказать", SafeClipboard.readPlainText(context))
        assertEquals("Ответ госоргана: отказать", SafeClipboardManager(context).getText()!!.text)
    }
}
