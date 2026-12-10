package com.khalenk.kai.appk.ui.components

import android.content.ClipData
import android.content.Context
import android.util.Log
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import android.content.ClipboardManager as AndroidClipboard
import androidx.compose.ui.platform.ClipboardManager as ComposeClipboard

/**
 * Безопасная работа с буфером обмена (v1.0.3–v1.0.4).
 *
 * Причина вылетов на Xiaomi (MIUI / HyperOS): текст, скопированный из браузера или мессенджера, лежит в
 * буфере как Spanned/HTML. Стандартный буфер Compose при системном «Вставить» над полем ввода превращает
 * его в AnnotatedString, перебирая стили (getSpans / getSpanStart / getSpanEnd). У MIUI-прошивок и
 * сторонних клавиатур индексы стилей бывают битыми (за пределами строки) — падает IndexOutOfBounds прямо
 * в главном потоке. Плюс SecurityException у primaryClip и coerceToText на чужом content://.
 *
 * Здесь содержимое буфера ВСЕГДА превращается в плоскую строку (`toString()` — стили отбрасываются, их
 * индексы даже не читаются) ДО того, как текст попадёт в Compose TextField, и обрезается до [MAX_CHARS].
 */
object SafeClipboard {
    private const val TAG = "SafeClipboard"

    /** Предел вставки: с запасом для любой отписки, но без зависания разметки текста на телефоне. */
    const val MAX_CHARS = 100_000

    /** Плоский текст буфера обмена или "" (буфер пуст, нет доступа, битое содержимое — без исключений). */
    fun readPlainText(context: Context): String = readPlainText(clipboard(context), context)

    fun readPlainText(cm: AndroidClipboard?, context: Context): String {
        if (cm == null) return ""
        return guarded("чтение буфера") {
            val clip = cm.primaryClip ?: return@guarded ""
            if (clip.itemCount <= 0) return@guarded ""
            plainText(clip.getItemAt(0), context)
        }
    }

    /**
     * Элемент буфера → плоская строка: сначала `item.text`, иначе `coerceToText(context)` (URI / Intent / HTML).
     * Только `toString()` — никаких getSpans, поэтому битые индексы Spanned не трогаются.
     */
    fun plainText(item: ClipData.Item?, context: Context): String {
        if (item == null) return ""
        return guarded("разбор элемента буфера") {
            val raw: CharSequence? = item.text ?: item.coerceToText(context)
            flatten(raw)
        }
    }

    /** CharSequence (в том числе Spanned с битыми стилями) → обычная строка не длиннее [MAX_CHARS]. */
    fun flatten(raw: CharSequence?): String {
        if (raw == null) return ""
        return guarded("преобразование текста") {
            val s = String(CharArray(minOf(raw.length, MAX_CHARS)) { raw[it] })
            s.replace("\u0000", "")
        }
    }

    fun hasText(cm: AndroidClipboard?): Boolean {
        if (cm == null) return false
        return guarded("проверка буфера", fallback = false) { cm.hasPrimaryClip() }
    }

    /** Записать простой текст в буфер; false — если система отказала. */
    fun writePlainText(cm: AndroidClipboard?, label: String, text: String): Boolean {
        if (cm == null) return false
        return guarded("запись в буфер", fallback = false) {
            cm.setPrimaryClip(ClipData.newPlainText(label, text))
            true
        }
    }

    fun clipboard(context: Context): AndroidClipboard? =
        guarded<AndroidClipboard?>("получение ClipboardManager", fallback = null) { context.getSystemService(AndroidClipboard::class.java) }

    /**
     * Любая ошибка чтения буфера — не повод закрывать приложение: SecurityException, IndexOutOfBounds,
     * BadParcelable, IllegalState, а также нехватка памяти на очень большом содержимом.
     */
    private inline fun <T> guarded(what: String, fallback: T, block: () -> T): T = try {
        block()
    } catch (e: Exception) {
        Log.w(TAG, "$what: ${e.javaClass.simpleName}")
        fallback
    } catch (e: OutOfMemoryError) {
        Log.w(TAG, "$what: нехватка памяти")
        fallback
    } catch (e: StackOverflowError) {
        Log.w(TAG, "$what: переполнение стека")
        fallback
    }

    private inline fun guarded(what: String, block: () -> String): String = guarded(what, "", block)
}

/** Текст из буфера обмена или null — для мест, где важно отличать «пусто». */
fun readClipboardText(cm: AndroidClipboard?, context: Context): String? =
    SafeClipboard.readPlainText(cm, context).takeIf { it.isNotEmpty() }

fun writeClipboardText(cm: AndroidClipboard?, label: String, text: String): Boolean =
    SafeClipboard.writePlainText(cm, label, text)

/**
 * Замена стандартного буфера Compose для ВСЕХ полей ввода приложения (в том числе системного меню
 * «Вставить» над полем на MIUI): Compose получает только плоский AnnotatedString без стилей.
 * Подключается в MainActivity через LocalClipboardManager.
 */
class SafeClipboardManager(private val context: Context) : ComposeClipboard {
    private val cm: AndroidClipboard? by lazy { SafeClipboard.clipboard(context) }

    override fun getText(): AnnotatedString? =
        SafeClipboard.readPlainText(cm, context).takeIf { it.isNotEmpty() }?.let { AnnotatedString(it) }

    override fun setText(annotatedString: AnnotatedString) {
        SafeClipboard.writePlainText(cm, "K-Ai APPK", annotatedString.text)
    }

    override fun hasText(): Boolean = SafeClipboard.hasText(cm)
}

/**
 * TextFieldValue с выделением и составным регионом IME строго внутри текста. Нужен, когда текст поля
 * заменяется извне (автоочистка ПДн укоротила строку, «Скрыть выделенное», вставка 15–30 тыс. символов),
 * а курсор/выделение остались от прежней, более длинной строки.
 */
fun safeFieldValue(text: String, selection: TextRange = TextRange(text.length), composition: TextRange? = null): TextFieldValue {
    val len = text.length
    val sel = TextRange(selection.start.coerceIn(0, len), selection.end.coerceIn(0, len))
    val comp = composition?.takeIf { it.min in 0..len && it.max in 0..len && !it.collapsed }
    return TextFieldValue(text, sel, comp)
}

/** Та же нормализация для значения, пришедшего из поля ввода. */
fun TextFieldValue.clamped(): TextFieldValue = safeFieldValue(text, selection, composition)
