package com.khalenk.kai.appk.ui.analyzer

import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import com.khalenk.kai.appk.ai.AllModelsFailedException
import com.khalenk.kai.appk.ai.AnalysisOutcome
import com.khalenk.kai.appk.ai.AuthRequiredException
import com.khalenk.kai.appk.ai.Credential
import com.khalenk.kai.appk.ai.GeminiError
import com.khalenk.kai.appk.ai.GeminiHttpException
import com.khalenk.kai.appk.auth.CredentialSource
import com.khalenk.kai.appk.pdf.PdfText
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/**
 * Вставка из буфера без падений (пустой буфер, 30 000 символов, автоочистка укорачивает текст) и
 * понятное окно при исчерпании общего бесплатного лимита (429) или отказе ключа (401/403).
 */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
class PasteAndKeyErrorsTest {

    private val dispatcher = UnconfinedTestDispatcher()
    private val env = object : AnalyzerEnvironment {
        override val lang = "ru"
        override val locked: StateFlow<Boolean> = MutableStateFlow(false)
        override val cleanDispatcher: CoroutineDispatcher = dispatcher
    }

    private fun viewModel(credential: Credential?, runner: AnalysisRunner) = AnalyzerViewModel(
        runner = runner,
        credentials = CredentialSource { credential },
        archive = { },
        pdf = { _, _ -> PdfText.Encrypted },
        env = env,
    )

    private val noRun = AnalysisRunner { _, _, _, _, _, _, _ -> error("не должен вызываться") }

    @Before
    fun setUp() = Dispatchers.setMain(dispatcher)

    @After
    fun tearDown() = Dispatchers.resetMain()

    // ---------------------------------------------------------------- вставка из буфера
    @Test
    fun pasteEmptyOrNullClipboard_doesNothing_andShowsHint() = runTest(dispatcher) {
        val vm = viewModel(null, noRun)
        vm.pasteText(DocKind.RESPONSE, null)
        assertEquals(NoticeKind.CLIPBOARD_EMPTY, vm.state.value.notice?.kind)
        vm.pasteText(DocKind.RESPONSE, "   \n\u0000 ")
        assertEquals("", vm.state.value.resp.raw)
        assertEquals(NoticeKind.CLIPBOARD_EMPTY, vm.state.value.notice?.kind)
    }

    @Test
    fun pasteLongText_30000chars_isCleaned_andCursorStaysInsideText() = runTest(dispatcher) {
        val vm = viewModel(null, noRun)
        val piece = "Иванов Иван Иванович, ИИН 900101300123, тел. +7 701 123 45 67. Ваше обращение рассмотрено. "
        val long = buildString { while (length < 30_000) append(piece) }.take(30_000)
        vm.pasteText(DocKind.RESPONSE, long)
        advanceUntilIdle()
        val d = vm.state.value.resp
        assertEquals(30_000, d.raw.length)
        assertFalse(d.edit.text.contains("900101300123"))
        // автоочистка укоротила текст — курсор в пределах новой строки
        assertTrue(d.edit.text.length < 30_000)
        assertTrue(d.edit.selection.max <= d.edit.text.length)
    }

    @Test
    fun autoCleanShortensText_whileCursorWasAtOldEnd_noIndexOutOfBounds() = runTest(dispatcher) {
        val vm = viewModel(null, noRun)
        vm.setRaw(DocKind.RESPONSE, "Ответ")
        advanceUntilIdle()
        val longer = "Ответ подписал исполнитель, тел. +7 701 123 45 67, e-mail ivanov@mail.kz, ИИН 900101300123"
        // поле предпросмотра держит выделение у конца длинного текста
        vm.editPreview(DocKind.RESPONSE, TextFieldValue(longer, TextRange(longer.length - 5, longer.length)))
        vm.setRaw(DocKind.RESPONSE, longer)
        advanceUntilIdle()
        val e = vm.state.value.resp.edit
        assertFalse(e.text.contains("900101300123"))
        assertTrue(e.selection.max <= e.text.length)
        // «Скрыть выделенное» и «Скрыть фразу везде» на новом тексте не падают
        vm.hideSelection(DocKind.RESPONSE)
        vm.selectedPhrase(DocKind.RESPONSE)
        assertTrue(vm.state.value.resp.edit.selection.max <= vm.state.value.resp.edit.text.length)
    }

    @Test
    fun pasteOverLimit_isTruncatedWithNotice() = runTest(dispatcher) {
        val vm = viewModel(null, noRun)
        vm.pasteText(DocKind.APPLICATION, "а".repeat(150_000))
        advanceUntilIdle()
        assertEquals(100_000, vm.state.value.app.raw.length)
    }

    // ---------------------------------------------------------------- ошибки ключа
    private suspend fun runWith(credential: Credential?, runner: AnalysisRunner): RunState {
        val vm = viewModel(credential, runner)
        // вставка без задержки: автоочистка выполняется сразу
        vm.pasteText(DocKind.RESPONSE, "Ваше обращение рассмотрено. Оснований нет.")
        vm.setConsent(true)
        vm.analyze()
        return vm.state.value.run
    }

    private val shared = Credential.ApiKey("AQ.Ab8" + "x".repeat(40), shared = true)
    private val personal = Credential.ApiKey("AIza" + "p".repeat(35), shared = false)
    private val quota = AnalysisRunner { _, _, _, _, _, _, _ -> throw AllModelsFailedException(listOf("m1: HTTP 429 RESOURCE_EXHAUSTED"), listOf(429)) }
    private val denied = AnalysisRunner { _, _, _, _, _, _, _ ->
        throw AuthRequiredException(GeminiHttpException(403, GeminiError(403, "PERMISSION_DENIED", "denied"), "m1"))
    }

    @Test
    fun sharedKey429_showsDailyLimitDialog() = runTest(dispatcher) {
        val r = runWith(shared, quota)
        advanceUntilIdle()
        assertEquals(ErrorKind.SHARED_LIMIT, (r as RunState.Error).kind)
    }

    @Test
    fun sharedKey401or403_showsDailyLimitDialog() = runTest(dispatcher) {
        assertEquals(ErrorKind.SHARED_LIMIT, (runWith(shared, denied) as RunState.Error).kind)
    }

    @Test
    fun personalKey429_isOrdinaryError_personalKey403_isKeyRejected() = runTest(dispatcher) {
        assertEquals(ErrorKind.ALL_MODELS_FAILED, (runWith(personal, quota) as RunState.Error).kind)
        assertEquals(ErrorKind.AUTH, (runWith(personal, denied) as RunState.Error).kind)
    }

    @Test
    fun noKeyAtAll_asksForPersonalKey() = runTest(dispatcher) {
        assertEquals(ErrorKind.NO_CREDENTIAL, (runWith(null, noRun) as RunState.Error).kind)
    }

    @Test
    fun sharedKeySuccess_runsWithoutAnySignIn() = runTest(dispatcher) {
        var used: Credential? = null
        val r = runWith(shared) { c, _, _, _, _, _, _ ->
            used = c
            AnalysisOutcome.OutOfScope("civil", "m1")
        }
        assertTrue(r is RunState.OutOfScope)
        assertEquals(shared, used)
    }
}
