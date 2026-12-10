package com.khalenk.kai.appk.ui.analyzer

import androidx.compose.ui.text.input.TextFieldValue
import com.khalenk.kai.appk.ui.components.safeFieldValue
import com.khalenk.kai.appk.ai.AnalysisResult
import com.khalenk.kai.appk.ai.Prompts
import com.khalenk.kai.appk.ai.Stage
import com.khalenk.kai.appk.pii.Masking

enum class DocKind { APPLICATION, RESPONSE }

/** Что показать под блоком загрузки PDF. */
sealed interface PdfNote {
    data class Loaded(val pages: Int, val partlyScanned: Boolean) : PdfNote
    data class Scan(val pages: Int) : PdfNote
    data object Encrypted : PdfNote
    data class Failed(val reason: String) : PdfNote
}

/** Один документ: исходник → автоочистка → итоговый текст (правится вручную или касанием). */
data class DocState(
    /** Исходный текст (из PDF или ручного ввода). Живёт только в памяти ViewModel. */
    val raw: String = "",
    /** Текст сразу после автоочистки (без ручных правок и фраз «везде»). */
    val autoText: String = "",
    val counts: Map<String, Int> = emptyMap(),
    /** Итоговый текст в режиме редактирования (с выделением для «Скрыть выделенное»). */
    val edit: TextFieldValue = TextFieldValue(""),
    /** Режим «Скрывать касанием»: токены и номера скрытых слов. */
    val tokens: List<String> = emptyList(),
    val masked: Set<Int> = emptySet(),
    val pdfProgress: Pair<Int, Int>? = null,
    val pdfNote: PdfNote? = null,
) {
    fun finalText(tapMode: Boolean): String = if (tapMode) Masking.tapText(tokens, masked) else edit.text

    fun withText(text: String, tapMode: Boolean): DocState = copy(
        // Новый текст (автоочистка могла его укоротить): курсор в конце, старое выделение и регион IME сброшены.
        edit = safeFieldValue(text),
        tokens = if (tapMode) Masking.tokenize(text) else emptyList(),
        masked = emptySet(),
    )

    val autoTotal: Int get() = counts.values.sum()
}

sealed interface RunState {
    data object Idle : RunState

    /** Идёт разбор: этап, модель-кандидат и сколько символов ответа уже пришло. */
    data class Running(val stage: Stage, val received: Int, val tail: String) : RunState

    data class Done(
        val result: AnalysisResult,
        val text: String,
        val markdown: String,
        val target: Prompts.Target,
        val lang: String,
        val model: String,
        /** both / response_only / from_scratch — строка сценария на экране результата, как на сайте. */
        val scenario: String = "both",
    ) : RunState

    /** Отказ по тематике — только решение модели (как на сайте: локального предфильтра нет). */
    data class OutOfScope(val area: String?, val model: String) : RunState

    /** Ошибка — честно, с тем, что ответил Google. */
    data class Error(val kind: ErrorKind, val details: List<String>) : RunState
}

/** [SHARED_LIMIT] — общий бесплатный ключ исчерпал дневной лимит (429) или отклонён (401/403). */
enum class ErrorKind { NO_CREDENTIAL, AUTH, SHARED_LIMIT, ALL_MODELS_FAILED, NETWORK, LOCKED }

data class AnalyzerState(
    val app: DocState = DocState(),
    val resp: DocState = DocState(),
    /** «Ваше ФИО» — только здесь, в памяти. Не попадает ни в БД, ни в сеть. */
    val ownName: String = "",
    val tapMode: Boolean = false,
    val hiddenPhrases: List<String> = emptyList(),
    /** Обязательное согласие по Закону РК № 94-V. Изначально пустое. */
    val consent: Boolean = false,
    val authority: String = "",
    val appealDate: String = "",
    val responseDate: String = "",
    val target: Prompts.Target = Prompts.Target.COMPLAINT,
    /** Иски в СМАС временно на доработке (version.json → "smasDisabled"); по умолчанию true. */
    val smasDisabled: Boolean = true,
    val run: RunState = RunState.Idle,
    val locked: Boolean = false,
    /** Последнее сообщение для пользователя (код строки + число). */
    val notice: Notice? = null,
    /** Строка под кнопкой «Проанализировать отписку» — как #law-msg на сайте. */
    val formMessage: FormMessage? = null,
) {
    val appText: String get() = app.finalText(tapMode)
    val respText: String get() = resp.finalText(tapMode)
    val running: Boolean get() = run is RunState.Running

    /**
     * Кнопка «Проанализировать отписку» — как на сайте: `disabled = locked || !consent` (и на время разбора).
     * Наличие текста проверяется при нажатии: ответ ≥ 30 символов или описание ситуации ≥ 30 символов.
     */
    val canAnalyze: Boolean
        get() = consent && !running && !locked

    fun doc(kind: DocKind) = if (kind == DocKind.APPLICATION) app else resp
}

enum class NoticeKind { HIDDEN_SELECTION, NO_SELECTION, HIDDEN_EVERYWHERE, NOTHING_FOUND, RESET, RAW_CHANGED, SAVED, COPIED, EXPORTED, EXPORT_FAILED, CLIPBOARD_EMPTY, PASTE_TRUNCATED, CLEAN_FAILED }

/** Сообщения под кнопкой запуска (law.needConsent / law.needEither / law.recheck на сайте). */
enum class FormMessage { NEED_CONSENT, NEED_EITHER, RECHECK }

data class Notice(val kind: NoticeKind, val count: Int = 0, val id: Long = System.nanoTime())
