package com.khalenk.kai.appk.crash

import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Перехватчик сбоев: стектрейс сохраняется локально, показывается один раз и удаляется. */
@RunWith(RobolectricTestRunner::class)
class CrashReporterTest {

    private val dir: File = Files.createTempDirectory("kai-crash").toFile()
    private val store = CrashStore(File(dir, CrashStore.FILE_NAME)) { 0L }

    @Test
    fun noCrash_nothingPending() {
        assertNull(store.pending())
    }

    @Test
    fun uncaughtError_isSaved_andPassedToSystemHandler() {
        var passed: Throwable? = null
        val reporter = CrashReporter(store, "1.0.4 (5)") { _, e -> passed = e }
        val error = IndexOutOfBoundsException("setSpan (120 ... 9000) ends beyond length 42")
        reporter.uncaughtException(Thread.currentThread(), error)
        assertSame(error, passed)
        val text = store.pending()!!
        assertTrue(text.startsWith("K-Ai APPK 1.0.4 (5)"))
        assertTrue(text.contains("IndexOutOfBoundsException"))
        assertTrue(text.contains("setSpan (120 ... 9000)"))
        assertTrue(text.contains("\tat "))
    }

    @Test
    fun afterDialog_reportIsDeleted() {
        store.save(Thread.currentThread(), IllegalStateException("x"), "1.0.4 (5)")
        store.clear()
        assertNull(store.pending())
    }

    @Test
    fun reportIsLimitedInSize() {
        fun deep(n: Int): Nothing = if (n == 0) throw RuntimeException("deep") else deep(n - 1)
        val e = try { deep(3_000) } catch (t: RuntimeException) { t }
        store.save(Thread.currentThread(), e, "1.0.4 (5)")
        assertTrue(store.pending()!!.length <= CrashStore.MAX_CHARS)
    }

    /** v1.0.5: сбой Android 12 — ExceptionInInitializerError, причина которой видна только в «Caused by». */
    @Test
    fun report_containsWholeCauseChain() {
        val root = IllegalArgumentException("Unsupported flags: 256")
        val error = RuntimeException("Ошибка автоочистки", ExceptionInInitializerError(root))
        store.save(Thread.currentThread(), error, "1.0.5 (6)")
        val text = store.pending()!!
        assertTrue(text, text.contains("Первопричина: java.lang.IllegalArgumentException: Unsupported flags: 256"))
        assertTrue(text, text.contains("Caused by: java.lang.ExceptionInInitializerError"))
        assertTrue(text, text.contains("Caused by: java.lang.IllegalArgumentException: Unsupported flags: 256"))
        assertTrue(text, text.contains(error.stackTraceToString().lines().first()))
    }

    @Test
    fun longTrace_isShortened_butKeepsEveryCause() {
        fun deep(n: Int): Nothing = if (n == 0) throw IllegalStateException("глубоко") else deep(n - 1)
        val inner = try { deep(3_000) } catch (t: IllegalStateException) { t }
        val error = ExceptionInInitializerError(RuntimeException("обёртка", inner))
        store.save(Thread.currentThread(), error, "1.0.5 (6)")
        val text = store.pending()!!
        assertTrue(text.length <= CrashStore.MAX_CHARS)
        assertTrue(text, text.contains("Первопричина: java.lang.IllegalStateException: глубоко"))
        assertTrue(text, text.contains("Caused by: java.lang.RuntimeException: обёртка"))
        assertTrue(text, text.contains("Caused by: java.lang.IllegalStateException: глубоко"))
        assertTrue(text, text.contains("\tat "))
    }

    @Test
    fun causeChain_stopsOnCycles() {
        val a = IllegalStateException("a")
        val b = IllegalArgumentException("b", a)
        a.initCause(b)
        assertEquals(listOf<Throwable>(a, b), CrashStore.causeChain(a))
    }

    @Test
    fun installTwice_keepsSingleReporter() {
        val before = Thread.getDefaultUncaughtExceptionHandler()
        try {
            val first = CrashReporter.install(store, "1.0.4 (5)")
            val second = CrashReporter.install(store, "1.0.4 (5)")
            assertSame(first, second)
            assertSame(first, Thread.getDefaultUncaughtExceptionHandler())
        } finally {
            Thread.setDefaultUncaughtExceptionHandler(before)
        }
        assertEquals(before, Thread.getDefaultUncaughtExceptionHandler())
    }
}
