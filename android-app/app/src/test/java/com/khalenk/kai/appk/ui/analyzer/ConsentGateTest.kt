package com.khalenk.kai.appk.ui.analyzer

import androidx.compose.ui.text.input.TextFieldValue
import com.khalenk.kai.appk.ai.AnalysisOutcome
import com.khalenk.kai.appk.ai.Credential
import com.khalenk.kai.appk.ai.Prompts
import com.khalenk.kai.appk.ai.ResultFinalizer
import com.khalenk.kai.appk.ai.TestAnswers
import com.khalenk.kai.appk.auth.CredentialSource
import com.khalenk.kai.appk.data.AnalysisEntity
import com.khalenk.kai.appk.pdf.PdfText
import com.khalenk.kai.appk.pii.PiiShredder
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
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/**
 * Запуск разбора — логика кнопки сайта (app.js, #analyze): без согласия по № 94-V ничего не уходит; последний проход
 * шреддера; нужен ответ ≥ 30 символов или описание ≥ 30 символов; локального фильтра тематики нет (v1.0.7).
 */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
class ConsentGateTest {

    private val dispatcher = UnconfinedTestDispatcher()
    private var runs = 0
    private var credentialCalls = 0
    private val sent = ArrayList<Pair<String, String>>()
    private var sentMeta: Prompts.Meta? = null
    private val saved = ArrayList<AnalysisEntity>()
    private val locked = MutableStateFlow(false)

    private val env = object : AnalyzerEnvironment {
        override val lang = "ru"
        override val locked: StateFlow<Boolean> = this@ConsentGateTest.locked
        override val cleanDispatcher: CoroutineDispatcher = dispatcher
    }

    private fun viewModel() = AnalyzerViewModel(
        runner = { _, application, response, meta, _, _, _ ->
            runs++
            sent += application to response
            sentMeta = meta
            AnalysisOutcome.Success(ResultFinalizer.finalize(TestAnswers.inScope(), "ru"), "m1", "{}")
        },
        credentials = CredentialSource {
            credentialCalls++
            Credential.ApiKey("AIza-test-key-0000000000000000000000000")
        },
        archive = { saved += it },
        pdf = { _, _ -> PdfText.Encrypted },
        env = env,
    )

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    private val response = "Ваше обращение рассмотрено. Разъясняем, что вопрос будет рассмотрен при наличии финансирования."

    @Test
    fun consentIsUncheckedByDefault_buttonDisabled_andAnalyzeSendsNothing() = runTest(dispatcher) {
        val vm = viewModel()
        vm.setRaw(DocKind.RESPONSE, response)
        advanceUntilIdle()
        assertFalse(vm.state.value.consent)
        assertFalse(vm.state.value.canAnalyze)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(0, runs)
        assertEquals(0, credentialCalls)
        assertEquals(FormMessage.NEED_CONSENT, vm.state.value.formMessage)
        assertEquals(RunState.Idle, vm.state.value.run)
        vm.setConsent(true)
        assertTrue(vm.state.value.canAnalyze)
        assertNull(vm.state.value.formMessage)
    }

    @Test
    fun bothTexts_areCleanedSeparately_andOnlyCleanTextsAreSent() = runTest(dispatcher) {
        val vm = viewModel()
        vm.setRaw(DocKind.APPLICATION, "Заявитель Ахметов Ерлан Серикович, тел. +7 701 123 45 67. Прошу установить фонари во дворе.")
        vm.setRaw(DocKind.RESPONSE, "$response Исп. Сейтқали Ә.Б., тел. 8 (7172) 55-44-33")
        vm.setOwnName("Ахметов Ерлан Серикович")
        advanceUntilIdle()
        val s = vm.state.value
        assertFalse(s.appText.contains("Ахметов"))
        assertFalse(s.appText.contains("701 123"))
        assertFalse(s.respText.contains("55-44-33"))
        assertTrue(s.appText.contains("фонари"))
        assertTrue(s.respText.contains("финансирования"))
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(1, runs)
        val (app, resp) = sent.single()
        assertEquals(app, PiiShredder.clean(app, "Ахметов Ерлан Серикович").text)
        assertFalse(app.contains("Ахметов") || resp.contains("Сейтқали") || resp.contains("55-44-33"))
        assertTrue(vm.state.value.run is RunState.Done)
        assertEquals(1, saved.size)
    }

    @Test
    fun manualCleanUp_hideEverywhere_andSelection_reachTheRequest() = runTest(dispatcher) {
        val vm = viewModel()
        vm.setRaw(DocKind.RESPONSE, "$response ТОО «Ромашка» обслуживает двор.")
        advanceUntilIdle()
        vm.hideEverywhere("Ромашка")
        val text = vm.state.value.resp.edit.text
        val start = text.indexOf("двор")
        vm.editPreview(DocKind.RESPONSE, TextFieldValue(text, androidx.compose.ui.text.TextRange(start, start + 4)))
        vm.hideSelection(DocKind.RESPONSE)
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        val resp = sent.single().second
        assertFalse(resp, resp.contains("Ромашка"))
        assertFalse(resp, resp.contains("двор"))
    }

    @Test
    fun piiTypedBackIntoPreview_isCaughtByLastPass_andConsentMustBeGivenAgain() = runTest(dispatcher) {
        val vm = viewModel()
        vm.setRaw(DocKind.RESPONSE, response)
        advanceUntilIdle()
        vm.editPreview(DocKind.RESPONSE, TextFieldValue("$response Звоните: +7 701 123 45 67"))
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(0, runs)
        assertEquals(FormMessage.RECHECK, vm.state.value.formMessage)
        assertFalse(vm.state.value.consent)
        assertFalse(vm.state.value.respText.contains("701 123"))
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(1, runs)
    }

    @Test
    fun noTextOrTooShort_needEither_evenWithConsent() = runTest(dispatcher) {
        val vm = viewModel()
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(FormMessage.NEED_EITHER, vm.state.value.formMessage)
        vm.setRaw(DocKind.RESPONSE, "Оснований нет.")
        advanceUntilIdle()
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(0, runs)
        assertEquals(FormMessage.NEED_EITHER, vm.state.value.formMessage)
    }

    @Test
    fun shortResponse_isTreatedAsNoResponse_andDescriptionGoesFromScratch() = runTest(dispatcher) {
        val vm = viewModel()
        vm.setRaw(DocKind.APPLICATION, "Акимат третий месяц не отвечает на заявление о предоставлении земельного участка под ИЖС.")
        vm.setRaw(DocKind.RESPONSE, "Оснований нет.")
        advanceUntilIdle()
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(1, runs)
        assertEquals("", sent.single().second)
        assertEquals("from_scratch", sentMeta?.scenario)
    }

    @Test
    fun anyEditAfterConsent_unticksIt() = runTest(dispatcher) {
        val vm = viewModel()
        vm.setRaw(DocKind.RESPONSE, "Ответ подписал Ержанов")
        advanceUntilIdle()
        vm.setConsent(true)
        vm.editPreview(DocKind.RESPONSE, TextFieldValue("Ответ подписал"))
        assertFalse(vm.state.value.consent)
        vm.setConsent(true)
        vm.hideEverywhere("подписал")
        assertFalse(vm.state.value.consent)
        vm.setConsent(true)
        vm.setRaw(DocKind.RESPONSE, "Новый текст")
        advanceUntilIdle()
        assertFalse(vm.state.value.consent)
    }

    /** v1.0.7: на телефоне нет строкового предфильтра — как на сайте, любой текст доходит до запроса в Gemini. */
    @Test
    fun disputeThatLookedSubstantive_isNotBlockedOnPhone_andReachesGemini() = runTest(dispatcher) {
        val vm = viewModel()
        vm.setRaw(DocKind.APPLICATION, "Земельная комиссия акимата отказала в предоставлении земельного участка, сосед " +
            "ссылается на границы участка, в ответе упомянуты Трудовой кодекс и налоги.")
        vm.setRaw(DocKind.RESPONSE, response)
        advanceUntilIdle()
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(1, runs)
        assertEquals(1, credentialCalls)
        assertTrue(vm.state.value.run is RunState.Done)
    }

    @Test
    fun stoppedService_blocksAnalysis() = runTest(dispatcher) {
        val vm = viewModel()
        vm.setRaw(DocKind.RESPONSE, response)
        advanceUntilIdle()
        vm.setConsent(true)
        locked.value = true
        assertFalse(vm.state.value.canAnalyze)
        vm.analyze()
        assertEquals(0, runs)
    }
}
