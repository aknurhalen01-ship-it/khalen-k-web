package com.khalenk.kai.appk.pdf

import android.content.Context
import android.net.Uri
import android.util.Log
import com.tom_roush.pdfbox.android.PDFBoxResourceLoader
import com.tom_roush.pdfbox.pdmodel.PDDocument
import com.tom_roush.pdfbox.pdmodel.encryption.InvalidPasswordException
import com.tom_roush.pdfbox.text.PDFTextStripper
import java.io.FileNotFoundException
import java.io.IOException
import java.io.InputStream
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

/** Итог извлечения текста из PDF. */
sealed interface PdfText {
    /** Текстовый слой найден. [likelyScan] — страниц без текста больше половины (часть документа — скан). */
    data class Ok(val text: String, val pages: Int, val likelyScan: Boolean) : PdfText

    /** Текстового слоя нет: это скан/фото — нужен ручной ввод (или PDF с распознанным текстом). */
    data class NoTextLayer(val pages: Int) : PdfText

    data object Encrypted : PdfText
    data class Error(val reason: String) : PdfText
}

/**
 * Локальное извлечение текста PDF (pdfbox-android): кириллица и казахские буквы читаются из ToUnicode-карт
 * шрифтов. Файл никуда не отправляется и не копируется — читается поток из content://.
 *
 * v1.0.4 (вылеты на Xiaomi): весь разбор идёт только в Dispatchers.IO; PDFBoxResourceLoader.init вызывается
 * перед каждым открытием документа; любая ошибка — повреждённый файл, RuntimeException внутри PdfBox,
 * нехватка памяти, переполнение стека на «кривых» PDF, нет доступа к файлу — превращается в понятное
 * сообщение [PdfText.Error], а не закрывает приложение.
 */
class PdfTextExtractor(private val context: Context) {

    suspend fun extract(uri: Uri, onProgress: (done: Int, total: Int) -> Unit): PdfText = withContext(Dispatchers.IO) {
        val app = context.applicationContext
        val tooBig = sizeOf(uri)?.let { it > MAX_BYTES } == true
        if (tooBig) return@withContext PdfText.Error(TOO_BIG)
        extractFrom(
            init = { PDFBoxResourceLoader.init(app) },
            open = { app.contentResolver.openInputStream(uri) },
            onProgress = onProgress,
        )
    }

    private fun sizeOf(uri: Uri): Long? = try {
        context.contentResolver.openFileDescriptor(uri, "r")?.use { it.statSize.takeIf { s -> s >= 0 } }
    } catch (e: Exception) {
        // размер узнать не удалось (провайдер не даёт дескриптор) — читаем поток как есть
        Log.i(TAG, "Размер PDF неизвестен: ${e.javaClass.simpleName}")
        null
    }

    companion object {
        private const val TAG = "PdfTextExtractor"
        private const val MIN_LETTERS_PER_PAGE = 20

        /** Больше 40 МБ — это уже не письмо госоргана, а риск нехватки памяти на телефоне. */
        const val MAX_BYTES = 40L * 1024 * 1024

        const val TOO_BIG = "файл больше 40 МБ"
        const val NO_ACCESS = "нет доступа к файлу"
        const val NOT_OPENED = "файл не открывается"
        const val DAMAGED = "файл повреждён или это не PDF"
        const val NO_MEMORY = "не хватило памяти телефона — попробуйте PDF меньшего размера"

        /**
         * Безопасное извлечение: [init] (PDFBoxResourceLoader.init), [open] (поток файла) и разбор под
         * перехватом всех ошибок. Отмена корутины пробрасывается дальше. Вынесено отдельно для unit-тестов.
         */
        suspend fun extractFrom(
            init: () -> Unit,
            open: () -> InputStream?,
            onProgress: (Int, Int) -> Unit,
        ): PdfText = try {
            init()
            val input = open() ?: return PdfText.Error(NOT_OPENED)
            input.use { stream -> PDDocument.load(stream).use { doc -> read(doc, onProgress) } }
        } catch (e: CancellationException) {
            throw e
        } catch (e: InvalidPasswordException) {
            PdfText.Encrypted
        } catch (e: SecurityException) {
            Log.w(TAG, "PDF: ${e.javaClass.simpleName}")
            PdfText.Error(NO_ACCESS)
        } catch (e: FileNotFoundException) {
            Log.w(TAG, "PDF: ${e.javaClass.simpleName}")
            PdfText.Error(NOT_OPENED)
        } catch (e: IOException) {
            Log.w(TAG, "PDF: ${e.javaClass.simpleName}")
            PdfText.Error(DAMAGED)
        } catch (e: RuntimeException) {
            // IllegalArgument, ClassCast, IndexOutOfBounds, NullPointer внутри PdfBox на нестандартных PDF
            Log.w(TAG, "PDF: ${e.javaClass.simpleName}")
            PdfText.Error(DAMAGED)
        } catch (e: OutOfMemoryError) {
            Log.w(TAG, "PDF: нехватка памяти")
            PdfText.Error(NO_MEMORY)
        } catch (e: StackOverflowError) {
            Log.w(TAG, "PDF: переполнение стека")
            PdfText.Error(DAMAGED)
        } catch (e: ExceptionInInitializerError) {
            Log.w(TAG, "PDF: ошибка инициализации PdfBox")
            PdfText.Error(DAMAGED)
        } catch (e: NoClassDefFoundError) {
            Log.w(TAG, "PDF: класс PdfBox недоступен")
            PdfText.Error(DAMAGED)
        }

        private suspend fun read(doc: PDDocument, onProgress: (Int, Int) -> Unit): PdfText {
            val total = doc.numberOfPages
            if (total == 0) return PdfText.NoTextLayer(0)
            val stripper = PDFTextStripper().apply { sortByPosition = true }
            val sb = StringBuilder()
            var emptyPages = 0
            onProgress(0, total)
            for (page in 1..total) {
                currentCoroutineContext().ensureActive()
                stripper.startPage = page
                stripper.endPage = page
                val text = stripper.getText(doc)
                if (letters(text) < MIN_LETTERS_PER_PAGE) emptyPages++
                sb.append(text.trimEnd()).append("\n\n")
                onProgress(page, total)
            }
            val all = normalize(sb.toString())
            return if (letters(all) < MIN_LETTERS_PER_PAGE) {
                PdfText.NoTextLayer(total)
            } else {
                PdfText.Ok(all, total, likelyScan = emptyPages * 2 > total)
            }
        }

        fun letters(text: String): Int = text.count { Character.isLetter(it) }

        /** Убирает лишние пробелы и пустые строки, которые оставляет PDF-разметка. */
        fun normalize(text: String): String = text
            .replace("\r\n", "\n")
            .replace(Regex("[ \\t\\u00A0]+"), " ")
            .replace(Regex(" *\n *"), "\n")
            .replace(Regex("\n{3,}"), "\n\n")
            .trim()
    }
}
