package com.khalenk.kai.appk.ui.analyzer

import android.net.Uri
import android.util.Log
import com.khalenk.kai.appk.pdf.PdfTextExtractor
import kotlinx.coroutines.CancellationException
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.khalenk.kai.appk.ai.AllModelsFailedException
import com.khalenk.kai.appk.ai.AnalysisOutcome
import com.khalenk.kai.appk.ai.AuthRequiredException
import com.khalenk.kai.appk.ai.Credential
import com.khalenk.kai.appk.ai.Prompts
import com.khalenk.kai.appk.ai.ReportRenderer
import com.khalenk.kai.appk.ai.Stage
import com.khalenk.kai.appk.auth.CredentialSource
import com.khalenk.kai.appk.data.AnalysisEntity
import com.khalenk.kai.appk.pdf.PdfText
import com.khalenk.kai.appk.pii.Masking
import com.khalenk.kai.appk.pii.PiiShredder
import com.khalenk.kai.appk.ui.components.clamped
import com.khalenk.kai.appk.ui.components.safeFieldValue
import dagger.hilt.android.lifecycle.HiltViewModel
import java.io.IOException
import javax.inject.Inject
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Запуск разбора (в приложении — [com.khalenk.kai.appk.ai.AnalysisEngine]). */
fun interface AnalysisRunner {
    suspend fun run(
        credential: Credential,
        application: String,
        response: String,
        meta: Prompts.Meta,
        lang: String,
        onStage: (Stage) -> Unit,
        onPartial: (String) -> Unit,
    ): AnalysisOutcome
}

fun interface ArchiveSaver {
    suspend fun save(entity: AnalysisEntity)
}

fun interface PdfSource {
    suspend fun extract(uri: Uri, onProgress: (Int, Int) -> Unit): PdfText
}

/** Окружение: язык интерфейса, остановка сервиса, поток для тяжёлой очистки. */
interface AnalyzerEnvironment {
    val lang: String
    val locked: StateFlow<Boolean>
    val cleanDispatcher: CoroutineDispatcher

    /** «Административный иск в СМАС» временно на доработке ("smasDisabled" в version.json; по умолчанию true). */
    val smasDisabled: StateFlow<Boolean> get() = SMAS_DISABLED_DEFAULT

    companion object {
        val SMAS_DISABLED_DEFAULT: StateFlow<Boolean> = MutableStateFlow(true)
    }
}

@HiltViewModel
class AnalyzerViewModel @Inject constructor(
    private val runner: AnalysisRunner,
    private val credentials: CredentialSource,
    private val archive: ArchiveSaver,
    private val pdf: PdfSource,
    private val env: AnalyzerEnvironment,
) : ViewModel() {

    private val _state = MutableStateFlow(AnalyzerState())
    val state: StateFlow<AnalyzerState> = _state.asStateFlow()

    private val cleanJobs = HashMap<DocKind, Job>()
    private var runJob: Job? = null

    init {
        viewModelScope.launch {
            env.locked.collect { locked -> _state.update { it.copy(locked = locked) } }
        }
        viewModelScope.launch {
            env.smasDisabled.collect { off ->
                _state.update {
                    // выбранный ранее иск в СМАС заменяется жалобой в eOtinish, пока СМАС на доработке
                    val target = if (off && it.target == Prompts.Target.SMAS) Prompts.Target.COMPLAINT else it.target
                    it.copy(smasDisabled = off, target = target)
                }
            }
        }
    }

    // ---------------------------------------------------------------- ввод и автоочистка
    fun setRaw(kind: DocKind, raw: String) {
        update(kind) { it.copy(raw = if (raw.length > MAX_INPUT) raw.take(MAX_INPUT) else raw) }
        scheduleClean(kind, debounceMs = 300)
    }

    /**
     * Кнопка «Вставить текст из буфера». [clip] уже прочитан безопасно (readClipboardText): null или пустой
     * буфер — только подсказка, без падения. Длинный текст (15–30 тыс. символов и больше) очищается от
     * нулевых символов, обрезается до [MAX_INPUT] и сразу проходит автоочистку ПДн, без ожидания ввода.
     */
    fun pasteText(kind: DocKind, clip: String?) {
        val text = clip?.replace("\u0000", "")?.replace("\r\n", "\n")?.trim().orEmpty()
        if (text.isEmpty()) {
            notify(NoticeKind.CLIPBOARD_EMPTY)
            return
        }
        val cut = text.length > MAX_INPUT
        update(kind) { it.copy(raw = if (cut) text.take(MAX_INPUT) else text, pdfNote = null) }
        if (cut) notify(NoticeKind.PASTE_TRUNCATED, MAX_INPUT)
        scheduleClean(kind, debounceMs = 0)
    }

    fun setOwnName(name: String) {
        _state.update { it.copy(ownName = name) }
        DocKind.entries.forEach { scheduleClean(it, debounceMs = 300) }
    }

    private fun scheduleClean(kind: DocKind, debounceMs: Long) {
        cleanJobs[kind]?.cancel()
        cleanJobs[kind] = viewModelScope.launch {
            if (debounceMs > 0) delay(debounceMs)
            cleanNow(kind)
        }
    }

    /** Автоочистка документа заново: шреддер + фразы, скрытые «везде». Любое изменение снимает согласие. */
    suspend fun cleanNow(kind: DocKind) {
        val s = _state.value
        val raw = s.doc(kind).raw
        val own = s.ownName
        val phrases = s.hiddenPhrases
        val cleaned = try {
            withContext(env.cleanDispatcher) {
                val r = PiiShredder.clean(raw, own)
                var t = r.text
                for (p in phrases) t = Masking.hidePhrase(t, p).first
                r to t
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(TAG_CLEAN, "Автоочистка: ${e.javaClass.simpleName}")
            null
        } catch (e: StackOverflowError) {
            Log.w(TAG_CLEAN, "Автоочистка: переполнение стека")
            null
        } catch (e: OutOfMemoryError) {
            Log.w(TAG_CLEAN, "Автоочистка: нехватка памяти")
            null
        } catch (e: LinkageError) {
            // ExceptionInInitializerError / NoClassDefFoundError (сбой v1.0.4 на Android 12): не закрываем приложение
            Log.w(TAG_CLEAN, "Автоочистка: ${e.javaClass.simpleName}")
            null
        }
        if (cleaned == null) {
            // Не падаем и не отправляем неочищенный текст: предпросмотр пуст, пользователь видит подсказку.
            _state.update { st ->
                st.withDoc(kind, st.doc(kind).copy(autoText = "", counts = emptyMap()).withText("", st.tapMode))
                    .copy(consent = false, notice = Notice(NoticeKind.CLEAN_FAILED))
            }
            return
        }
        val (auto, text) = cleaned
        val lostManual = s.doc(kind).let { it.autoText.isNotEmpty() && it.finalText(s.tapMode) != it.autoText }
        _state.update { st ->
            val d = st.doc(kind).copy(autoText = auto.text, counts = auto.counts).withText(text, st.tapMode)
            st.withDoc(kind, d).copy(
                consent = false,
                notice = if (lostManual) Notice(NoticeKind.RAW_CHANGED) else st.notice,
            )
        }
    }

    fun loadPdf(kind: DocKind, uri: Uri) {
        viewModelScope.launch {
            update(kind) { it.copy(pdfProgress = 0 to 0, pdfNote = null) }
            // Разбор PDF сам перехватывает ошибки; здесь — последний рубеж, чтобы сбой не закрыл приложение.
            val res = try {
                pdf.extract(uri) { done, total -> update(kind) { it.copy(pdfProgress = done to total) } }
            } catch (e: CancellationException) {
                update(kind) { it.copy(pdfProgress = null) }
                throw e
            } catch (e: Exception) {
                Log.w(TAG_CLEAN, "PDF: ${e.javaClass.simpleName}")
                PdfText.Error(PdfTextExtractor.DAMAGED)
            } catch (e: OutOfMemoryError) {
                Log.w(TAG_CLEAN, "PDF: нехватка памяти")
                PdfText.Error(PdfTextExtractor.NO_MEMORY)
            }
            update(kind) { it.copy(pdfProgress = null) }
            when (res) {
                is PdfText.Ok -> {
                    update(kind) { it.copy(raw = res.text.take(MAX_INPUT), pdfNote = PdfNote.Loaded(res.pages, res.likelyScan)) }
                    cleanNow(kind)
                }
                is PdfText.NoTextLayer -> update(kind) { it.copy(pdfNote = PdfNote.Scan(res.pages)) }
                PdfText.Encrypted -> update(kind) { it.copy(pdfNote = PdfNote.Encrypted) }
                is PdfText.Error -> update(kind) { it.copy(pdfNote = PdfNote.Failed(res.reason)) }
            }
        }
    }

    // ---------------------------------------------------------------- ручная доочистка предпросмотра
    fun editPreview(kind: DocKind, value: TextFieldValue) {
        val changed = value.text != _state.value.doc(kind).edit.text
        update(kind) { it.copy(edit = value.clamped()) }
        if (changed) untick()
    }

    fun setTapMode(on: Boolean) {
        _state.update { st ->
            val app = st.app.withText(st.app.finalText(st.tapMode), on)
            val resp = st.resp.withText(st.resp.finalText(st.tapMode), on)
            st.copy(tapMode = on, app = app, resp = resp)
        }
    }

    /** «Скрывать касанием»: слово → [СКРЫТО] (повторное касание возвращает слово). */
    fun tapToken(kind: DocKind, index: Int) {
        val d = _state.value.doc(kind)
        val masked = Masking.toggle(d.tokens, d.masked, index)
        if (masked == d.masked) return
        update(kind) { it.copy(masked = masked) }
        untick()
    }

    /** «Скрыть выделенное» в документе [kind] (выделение в поле редактирования). */
    fun hideSelection(kind: DocKind) {
        val d = _state.value.doc(kind)
        val sel = d.edit.selection
        val replaced = if (_state.value.tapMode) null else Masking.hideRange(d.edit.text, sel.min, sel.max)
        if (replaced == null) {
            notify(NoticeKind.NO_SELECTION)
            return
        }
        val caret = sel.min + Masking.MASK.length
        update(kind) { it.copy(edit = safeFieldValue(replaced, TextRange(caret))) }
        untick()
        notify(NoticeKind.HIDDEN_SELECTION, 1)
    }

    /** Выделенная фраза (для «Скрыть фразу везде»), если есть. */
    fun selectedPhrase(kind: DocKind): String? {
        val d = _state.value.doc(kind)
        if (_state.value.tapMode) return null
        val sel = d.edit.selection
        return d.edit.text.substring(sel.min.coerceIn(0, d.edit.text.length), sel.max.coerceIn(0, d.edit.text.length))
            .trim().takeIf { it.isNotEmpty() }
    }

    /** «Скрыть фразу везде» — сразу в обоих документах; фраза запоминается и применяется после повторной автоочистки. */
    fun hideEverywhere(phrase: String) {
        val p = phrase.trim()
        if (p.isEmpty()) return
        var total = 0
        _state.update { st ->
            fun apply(d: DocState): DocState {
                val (t, n) = Masking.hidePhrase(d.finalText(st.tapMode), p)
                total += n
                return d.withText(t, st.tapMode)
            }
            st.copy(app = apply(st.app), resp = apply(st.resp), hiddenPhrases = (st.hiddenPhrases + p).distinct())
        }
        untick()
        notify(if (total > 0) NoticeKind.HIDDEN_EVERYWHERE else NoticeKind.NOTHING_FOUND, total)
    }

    /** «Сбросить правки»: оба документа возвращаются к состоянию сразу после автоочистки. */
    fun resetEdits() {
        _state.update { st ->
            st.copy(
                app = st.app.withText(st.app.autoText, st.tapMode),
                resp = st.resp.withText(st.resp.autoText, st.tapMode),
                hiddenPhrases = emptyList(),
            )
        }
        untick()
        notify(NoticeKind.RESET)
    }

    fun setConsent(checked: Boolean) = _state.update {
        it.copy(consent = checked, formMessage = if (checked && it.formMessage == FormMessage.NEED_CONSENT) null else it.formMessage)
    }

    private fun untick() = _state.update { it.copy(consent = false) }

    // ---------------------------------------------------------------- детали обращения
    fun setAuthority(v: String) = _state.update { it.copy(authority = v) }
    fun setAppealDate(v: String) = _state.update { it.copy(appealDate = v) }
    fun setResponseDate(v: String) = _state.update { it.copy(responseDate = v) }
    fun setTarget(t: Prompts.Target) = _state.update {
        if (t == Prompts.Target.SMAS && it.smasDisabled) it else it.copy(target = t)
    }

    // ---------------------------------------------------------------- разбор
    /**
     * «Проанализировать отписку» — порядок обработчика нажатия на сайте (app.js, #analyze):
     *  1) без отметки согласия по № 94-V — «Подтвердите согласие…», ничего не отправляется;
     *  2) последний проход шреддера по ИТОГОВОМУ тексту предпросмотра (автоочистка + ручная дочистка): если он
     *     ещё что-то нашёл, предпросмотр обновляется, отметка снимается — «Перед отправкой фильтр нашёл…»;
     *  3) нужен ответ госоргана ≥ 30 символов ИЛИ описание ситуации в п. 1 ≥ 30 символов; короткий ответ = нет ответа;
     *  4) запрос в Gemini — без какого-либо локального фильтра тематики (на сайте его нет).
     */
    fun analyze() {
        val s = _state.value
        if (s.running || s.locked) return
        if (!s.consent) {
            _state.update { it.copy(formMessage = FormMessage.NEED_CONSENT) }
            return
        }
        runJob?.cancel()
        runJob = viewModelScope.launch {
            try {
                prepareAndRun(s)
            } catch (e: CancellationException) {
                throw e
            } catch (e: RuntimeException) {
                // Локальная очистка/постобработка не сработали: разбор останавливается, неочищенное не уходит.
                Log.w(TAG_CLEAN, "Разбор: ${e.javaClass.simpleName}")
                analysisFailed()
            } catch (e: LinkageError) {
                Log.w(TAG_CLEAN, "Разбор: ${e.javaClass.simpleName}")
                analysisFailed()
            } catch (e: StackOverflowError) {
                Log.w(TAG_CLEAN, "Разбор: переполнение стека")
                analysisFailed()
            }
        }
    }

    private suspend fun prepareAndRun(s: AnalyzerState) {
        val own = s.ownName
        val passes = withContext(env.cleanDispatcher) {
            DocKind.entries.associateWith { kind ->
                val cur = s.doc(kind).finalText(s.tapMode)
                cur to PiiShredder.clean(cur, own).text
            }
        }
        if (passes.values.any { (cur, again) -> cur != again }) {
            _state.update { st ->
                var next = st
                for ((kind, pair) in passes) {
                    if (pair.first != pair.second) next = next.withDoc(kind, next.doc(kind).withText(pair.second, next.tapMode))
                }
                next.copy(consent = false, formMessage = FormMessage.RECHECK)
            }
            return
        }
        val application = passes.getValue(DocKind.APPLICATION).second.trim()
        val resp = passes.getValue(DocKind.RESPONSE).second.trim()
        val response = if (resp.length >= MIN_TEXT) resp else ""
        if (response.isEmpty() && application.length < MIN_TEXT) {
            _state.update { it.copy(formMessage = FormMessage.NEED_EITHER) }
            return
        }
        if (s.target == Prompts.Target.SMAS && s.smasDisabled) {      // страховка: иск в СМАС не генерируется
            _state.update { it.copy(target = Prompts.Target.COMPLAINT) }
            return
        }
        _state.update { it.copy(formMessage = null) }
        runAnalysis(s, application, response)
    }
    fun cancel() {
        runJob?.cancel()
        _state.update { it.copy(run = RunState.Idle) }
    }

    fun dismissResult() = _state.update { it.copy(run = RunState.Idle) }

    private suspend fun runAnalysis(s: AnalyzerState, application: String, response: String) {
        val lang = env.lang
        val authority = withContext(env.cleanDispatcher) { PiiShredder.clean(s.authority.trim(), s.ownName).text }
        val scenario = Prompts.scenarioOf(application, response, s.target)
        val meta = Prompts.Meta(authority, s.appealDate.trim(), s.responseDate.trim(), s.target, scenario)
        // «Локальная очистка ПДн» уже завершена (два прохода шреддера); дальше — этапы движка
        setRun(RunState.Running(Stage.SANITIZE, 0, ""))

        // Приоритет: личный ключ → "publicApiKey" из version.json → резервный ключ сборки
        val credential = credentials.credential()
        if (credential == null) {
            setRun(RunState.Error(ErrorKind.NO_CREDENTIAL, emptyList()))
            return
        }
        val shared = credential is Credential.ApiKey && credential.shared
        run {
            try {
                val outcome = runner.run(credential, application, response, meta, lang,
                    onStage = { stage -> updateRunning { it.copy(stage = stage) } },
                    onPartial = { partial -> updateRunning { it.copy(received = partial.length, tail = partial.takeLast(TAIL)) } },
                )
                when (outcome) {
                    is AnalysisOutcome.Success -> {
                        val text = ReportRenderer.renderText(outcome.result, lang, s.target)
                        val md = ReportRenderer.renderMarkdown(outcome.result, lang, s.target)
                        archive.save(
                            AnalysisEntity(
                                createdAt = 0,
                                authority = authority,
                                target = s.target.key,
                                lang = lang,
                                model = outcome.model,
                                applicationClean = application,
                                responseClean = response,
                                resultText = text,
                                resultMarkdown = md,
                                draft = outcome.result.draftDocument,
                            ),
                        )
                        setRun(RunState.Done(outcome.result, text, md, s.target, lang, outcome.model, scenario))
                    }
                    is AnalysisOutcome.OutOfScope -> setRun(RunState.OutOfScope(outcome.area, outcome.model))
                }
                return
            } catch (e: AuthRequiredException) {
                val c = e.cause401or403
                val detail = "HTTP ${c.httpCode} ${c.error.status}".trim() + (c.error.message.takeIf { it.isNotEmpty() }?.let { " — $it" } ?: "")
                // Общий ключ отклонён (отключён, ограничен или исчерпан) — для человека это «лимит на сегодня»
                setRun(RunState.Error(if (shared) ErrorKind.SHARED_LIMIT else ErrorKind.AUTH, listOf(detail)))
                return
            } catch (e: AllModelsFailedException) {
                setRun(RunState.Error(if (shared && e.quotaExhausted) ErrorKind.SHARED_LIMIT else ErrorKind.ALL_MODELS_FAILED, e.attempts))
                return
            } catch (e: IOException) {
                setRun(RunState.Error(ErrorKind.NETWORK, listOf(e.javaClass.simpleName + (e.message?.let { ": $it" } ?: ""))))
                return
            }
        }
    }

    private fun analysisFailed() = _state.update { it.copy(run = RunState.Idle, notice = Notice(NoticeKind.CLEAN_FAILED)) }

    private fun setRun(run: RunState) = _state.update { it.copy(run = run) }

    private fun updateRunning(f: (RunState.Running) -> RunState.Running) = _state.update { st ->
        val r = st.run
        if (r is RunState.Running) st.copy(run = f(r)) else st
    }

    // ---------------------------------------------------------------- служебное
    fun notify(kind: NoticeKind, count: Int = 0) = _state.update { it.copy(notice = Notice(kind, count)) }

    fun noticeShown() = _state.update { it.copy(notice = null) }

    private fun update(kind: DocKind, f: (DocState) -> DocState) = _state.update { it.withDoc(kind, f(it.doc(kind))) }

    private fun AnalyzerState.withDoc(kind: DocKind, d: DocState) =
        if (kind == DocKind.APPLICATION) copy(app = d) else copy(resp = d)

    private companion object {
        const val TAIL = 600
        const val TAG_CLEAN = "AnalyzerViewModel"

        /** Предел одного документа: с запасом для любой отписки и обращения, но без зависаний телефона. */
        const val MAX_INPUT = 100_000

        /** Как на сайте и сервере: текст короче 30 символов считается отсутствующим. */
        const val MIN_TEXT = 30
    }
}
