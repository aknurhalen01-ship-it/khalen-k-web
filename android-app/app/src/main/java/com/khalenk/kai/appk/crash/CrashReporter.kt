package com.khalenk.kai.appk.crash

import android.os.Build
import android.util.Log
import java.io.File
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Локальный журнал последнего сбоя (v1.0.4). Файл лежит только в закрытом каталоге приложения
 * (noBackupFilesDir), никуда не отправляется; пользователь сам копирует текст кнопкой в диалоге.
 */
class CrashStore(private val file: File, private val now: () -> Long = System::currentTimeMillis) {

    /** Записать отчёт о сбое. Ошибки записи не должны мешать штатному завершению процесса. */
    fun save(thread: Thread, error: Throwable, appVersion: String) {
        try {
            file.parentFile?.mkdirs()
            file.writeText(format(thread, error, appVersion, now()), Charsets.UTF_8)
        } catch (e: IOException) {
            Log.w(TAG, "Не удалось сохранить отчёт о сбое: ${e.javaClass.simpleName}")
        } catch (e: SecurityException) {
            Log.w(TAG, "Нет доступа к файлу отчёта: ${e.javaClass.simpleName}")
        }
    }

    /** Текст последнего сбоя или null. */
    fun pending(): String? = try {
        if (file.exists()) file.readText(Charsets.UTF_8).takeIf { it.isNotBlank() } else null
    } catch (e: IOException) {
        Log.w(TAG, "Не удалось прочитать отчёт о сбое: ${e.javaClass.simpleName}")
        null
    }

    fun clear() {
        if (file.exists() && !file.delete()) Log.w(TAG, "Не удалось удалить отчёт о сбое")
    }

    companion object {
        private const val TAG = "CrashStore"
        const val FILE_NAME = "last_crash.txt"

        /** Предел отчёта: 48 КБ — помещается в сообщение мессенджера и вмещает длинные цепочки причин. */
        const val MAX_CHARS = 48_000

        /** Сколько причин (cause) разворачивать: защита от циклических и бесконечных цепочек. */
        private const val MAX_CAUSES = 12

        /** Сколько строк «at …» оставлять у каждого исключения цепочки, если полный стектрейс не помещается. */
        private const val FRAMES_PER_CAUSE = 25

        /**
         * Отчёт: шапка, затем «Первопричина» и вся цепочка причин одной строкой на звено — так «Caused by»
         * виден сразу, даже если стектрейс длинный (в v1.0.4 отчёт обрезался с конца и терял причину
         * ExceptionInInitializerError). Затем полный stackTraceToString(); если он не помещается в
         * [MAX_CHARS], у каждого звена цепочки остаются первые [FRAMES_PER_CAUSE] строк, но все «Caused by» сохраняются.
         */
        fun format(thread: Thread, error: Throwable, appVersion: String, time: Long): String {
            val chain = causeChain(error)
            val head = buildString {
                append("K-Ai APPK ").append(appVersion).append('\n')
                append("Время: ").append(SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.ROOT).format(Date(time))).append('\n')
                append("Устройство: ").append(Build.MANUFACTURER).append(' ').append(Build.MODEL)
                append(", Android ").append(Build.VERSION.RELEASE).append(" (API ").append(Build.VERSION.SDK_INT).append(")\n")
                append("Поток: ").append(thread.name).append("\n\n")
                append("Первопричина: ").append(oneLine(chain.last())).append('\n')
                append("Цепочка причин:\n")
                chain.forEachIndexed { i, t -> append(if (i == 0) "  " else "  Caused by: ").append(oneLine(t)).append('\n') }
                append('\n')
            }
            val full = error.stackTraceToString()
            if (head.length + full.length <= MAX_CHARS) return head + full
            return (head + compactTrace(chain)).take(MAX_CHARS)
        }

        /** Исключение и все его причины по порядку (без повторов, не длиннее [MAX_CAUSES]). */
        fun causeChain(error: Throwable): List<Throwable> {
            val out = ArrayList<Throwable>()
            var t: Throwable? = error
            while (t != null && out.size < MAX_CAUSES && out.none { it === t }) {
                out.add(t)
                t = t.cause
            }
            return out
        }

        private fun oneLine(t: Throwable): String =
            t.javaClass.name + (t.message?.let { ": " + it.replace('\n', ' ').take(300) } ?: "")

        private fun compactTrace(chain: List<Throwable>): String = buildString {
            chain.forEachIndexed { i, t ->
                if (i > 0) append("Caused by: ")
                append(t.toString()).append('\n')
                val frames = t.stackTrace
                frames.take(FRAMES_PER_CAUSE).forEach { append("\tat ").append(it).append('\n') }
                if (frames.size > FRAMES_PER_CAUSE) append("\t... ещё ").append(frames.size - FRAMES_PER_CAUSE).append('\n')
            }
        }
    }
}

/**
 * Глобальный перехватчик необработанных ошибок: сохраняет стектрейс в [CrashStore] и передаёт ошибку
 * прежнему обработчику (системному), чтобы Android корректно завершил процесс.
 */
class CrashReporter(
    private val store: CrashStore,
    private val appVersion: String,
    private val previous: Thread.UncaughtExceptionHandler?,
) : Thread.UncaughtExceptionHandler {

    override fun uncaughtException(thread: Thread, error: Throwable) {
        store.save(thread, error, appVersion)
        previous?.uncaughtException(thread, error)
    }

    companion object {
        fun install(store: CrashStore, appVersion: String): CrashReporter {
            val current = Thread.getDefaultUncaughtExceptionHandler()
            if (current is CrashReporter) return current
            return CrashReporter(store, appVersion, current).also(Thread::setDefaultUncaughtExceptionHandler)
        }
    }
}
