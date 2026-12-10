package com.khalenk.kai.appk.ui.components

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.net.Uri
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Безопасное чтение буфера обмена и курсор TextFieldValue строго внутри текста. */
@RunWith(RobolectricTestRunner::class)
class SafeClipboardTest {

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val cm = context.getSystemService(ClipboardManager::class.java)

    @Test
    fun noClipboardService_returnsNull() {
        assertNull(readClipboardText(null, context))
        assertFalse(writeClipboardText(null, "x", "y"))
    }

    @Test
    fun emptyClipboard_returnsNull_withoutCrash() {
        cm.clearPrimaryClip()
        assertNull(readClipboardText(cm, context))
        assertFalse(SafeClipboardManager(context).hasText() && SafeClipboardManager(context).getText() != null)
    }

    @Test
    fun longText_30000chars_isReadCompletely() {
        val long = buildString { repeat(1_500) { append("Ответ госоргана №$it. ") } }.take(30_000)
        assertTrue(writeClipboardText(cm, "test", long))
        val read = readClipboardText(cm, context)
        assertEquals(30_000, read!!.length)
        assertEquals(long, SafeClipboardManager(context).getText()!!.text)
    }

    @Test
    fun uriOnlyClip_doesNotCrash() {
        cm.setPrimaryClip(ClipData.newRawUri("pdf", Uri.parse("content://чужое.приложение/файл.pdf")))
        // coerceToText на чужом content:// может бросить исключение — здесь оно перехватывается
        val text = readClipboardText(cm, context)
        // результат — строка или null, но не исключение; пустая строка дальше считается пустым буфером
        assertTrue(text == null || text.length < 1_000)
    }

    @Test
    fun selectionOutsideText_isClamped() {
        val v = safeFieldValue("короткий", TextRange(25_000, 30_000), TextRange(29_000, 30_000))
        assertEquals(TextRange(8, 8), v.selection)
        assertNull(v.composition)
        assertEquals(TextRange(3, 6), safeFieldValue("abcdef", TextRange(3, 900)).selection)
        assertEquals(TextRange(6), safeFieldValue("abcdef").selection)
    }

    @Test
    fun clamped_keepsValidSelection() {
        val v = TextFieldValue("Ответ подписал Ержанов", TextRange(6, 14))
        assertEquals(v.selection, v.clamped().selection)
        assertEquals(v.text, v.clamped().text)
    }
}
