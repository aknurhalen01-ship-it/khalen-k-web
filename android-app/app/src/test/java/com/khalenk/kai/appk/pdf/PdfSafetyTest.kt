package com.khalenk.kai.appk.pdf

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import com.tom_roush.pdfbox.android.PDFBoxResourceLoader
import com.tom_roush.pdfbox.pdmodel.PDDocument
import com.tom_roush.pdfbox.pdmodel.PDPage
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.FileNotFoundException
import java.io.IOException
import java.io.InputStream
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Повреждённый PDF и любые ошибки чтения дают понятное сообщение, а не вылет приложения. */
@RunWith(RobolectricTestRunner::class)
class PdfSafetyTest {

    private val context: Context = ApplicationProvider.getApplicationContext()
    private val init = { PDFBoxResourceLoader.init(context) }

    @Before
    fun setUp() = PDFBoxResourceLoader.init(context)

    /** Повреждённый файл: понятная ошибка (или «нет текста»), но никогда не исключение и не текст из мусора. */
    private fun assertSafe(r: PdfText) = assertTrue(r.toString(), r is PdfText.Error || r is PdfText.NoTextLayer)

    private suspend fun extract(open: () -> InputStream?, initFn: () -> Unit = init) =
        PdfTextExtractor.extractFrom(initFn, open) { _, _ -> }

    @Test
    fun corruptedBytes_areReportedAsDamaged() = runTest {
        val garbage = "%PDF-1.7\n1 0 obj << /Type /Catalog /Pages 9 0 R >>\nстрока без конца".toByteArray()
        assertSafe(extract({ ByteArrayInputStream(garbage) }))
    }

    @Test
    fun notAPdfAtAll_andEmptyFile_areReportedAsDamaged() = runTest {
        assertSafe(extract({ ByteArrayInputStream("Это не PDF".toByteArray()) }))
        assertSafe(extract({ ByteArrayInputStream(ByteArray(0)) }))
    }

    @Test
    fun truncatedValidPdf_isReportedAsDamaged() = runTest {
        val bytes = ByteArrayOutputStream().also { out -> PDDocument().use { it.addPage(PDPage()); it.save(out) } }.toByteArray()
        val cut = bytes.copyOf(bytes.size / 3)
        assertSafe(extract({ ByteArrayInputStream(cut) }))
    }

    @Test
    fun validPdfWithoutText_isScanNotCrash() = runTest {
        val bytes = ByteArrayOutputStream().also { out -> PDDocument().use { it.addPage(PDPage()); it.save(out) } }.toByteArray()
        assertEquals(PdfText.NoTextLayer(1), extract({ ByteArrayInputStream(bytes) }))
    }

    @Test
    fun streamFailingMidway_isReportedAsDamaged() = runTest {
        val failing = object : InputStream() {
            var n = 0
            override fun read(): Int = if (n++ < 20) '%'.code else throw IOException("обрыв чтения")
        }
        assertSafe(extract({ failing }))
    }

    @Test
    fun accessErrors_areExplained() = runTest {
        assertEquals(PdfText.Error(PdfTextExtractor.NOT_OPENED), extract({ null }))
        assertEquals(PdfText.Error(PdfTextExtractor.NO_ACCESS), extract({ throw SecurityException("Permission Denial") }))
        assertEquals(PdfText.Error(PdfTextExtractor.NOT_OPENED), extract({ throw FileNotFoundException("нет файла") }))
    }

    @Test
    fun outOfMemoryAndPdfBoxInitFailure_doNotCrash() = runTest {
        assertEquals(PdfText.Error(PdfTextExtractor.NO_MEMORY), extract({ throw OutOfMemoryError("Failed to allocate") }))
        assertEquals(
            PdfText.Error(PdfTextExtractor.DAMAGED),
            extract({ ByteArrayInputStream(ByteArray(1)) }, initFn = { throw IllegalStateException("resources") }),
        )
    }
}
