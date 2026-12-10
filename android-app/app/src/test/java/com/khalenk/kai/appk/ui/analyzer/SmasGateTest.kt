package com.khalenk.kai.appk.ui.analyzer

import com.khalenk.kai.appk.ai.AnalysisOutcome
import com.khalenk.kai.appk.ai.Credential
import com.khalenk.kai.appk.ai.Prompts
import com.khalenk.kai.appk.ai.ResultFinalizer
import com.khalenk.kai.appk.ai.TestAnswers
import com.khalenk.kai.appk.auth.CredentialSource
import com.khalenk.kai.appk.pdf.PdfText
import com.khalenk.kai.appk.update.SmasFlag
import com.khalenk.kai.appk.update.UpdateCheckResult
import com.khalenk.kai.appk.update.UpdateChecker
import com.khalenk.kai.appk.update.ServiceLockStore
import com.khalenk.kai.appk.update.VersionFeed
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
 * v1.0.9: «Административный иск в СМАС» временно на доработке. Флаг "smasDisabled" приходит из version.json
 * (переключатель в ME на khalen-k.com), по умолчанию true; пока он true — иск в СМАС не выбирается и не
 * генерируется, жалоба в eOtinish и первичное обращение работают; false снимает блокировку без нового APK.
 */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
class SmasGateTest {

    private val dispatcher = UnconfinedTestDispatcher()
    private val metas = ArrayList<Prompts.Meta>()
    private val smas = MutableStateFlow(true)

    private val env = object : AnalyzerEnvironment {
        override val lang = "ru"
        override val locked: StateFlow<Boolean> = MutableStateFlow(false)
        override val cleanDispatcher: CoroutineDispatcher = dispatcher
        override val smasDisabled: StateFlow<Boolean> = smas
    }

    private fun viewModel(environment: AnalyzerEnvironment = env) = AnalyzerViewModel(
        runner = { _, _, _, meta, _, _, _ ->
            metas += meta
            AnalysisOutcome.Success(ResultFinalizer.finalize(TestAnswers.inScope(), "ru"), "m1", "{}")
        },
        credentials = CredentialSource { Credential.ApiKey("AIza-test-key-0000000000000000000000000") },
        archive = { },
        pdf = { _, _ -> PdfText.Encrypted },
        env = environment,
    )

    private val response = "Ваше обращение рассмотрено. Разъясняем, что вопрос будет рассмотрен при наличии финансирования."

    @Before
    fun setUp() = Dispatchers.setMain(dispatcher)

    @After
    fun tearDown() = Dispatchers.resetMain()

    @Test
    fun smasFlag_parse_onlyBooleanField() {
        assertEquals(true, SmasFlag.parse("""{"smasDisabled": true}"""))
        assertEquals(false, SmasFlag.parse("""{"smasDisabled": false}"""))
        assertNull(SmasFlag.parse("""{"versionCode": 10}"""))
        assertNull(SmasFlag.parse("""{"smasDisabled": "false"}"""))
        assertNull(SmasFlag.parse("not json"))
        assertNull(SmasFlag.parse(null))
        assertTrue(SmasFlag.DEFAULT)
    }

    @Test
    fun defaultEnvironment_disablesSmas() = runTest(dispatcher) {
        val legacy = object : AnalyzerEnvironment {           // без своего smasDisabled — значение по умолчанию
            override val lang = "ru"
            override val locked: StateFlow<Boolean> = MutableStateFlow(false)
            override val cleanDispatcher: CoroutineDispatcher = dispatcher
        }
        val vm = viewModel(legacy)
        advanceUntilIdle()
        assertTrue(vm.state.value.smasDisabled)
        vm.setTarget(Prompts.Target.SMAS)
        assertEquals(Prompts.Target.COMPLAINT, vm.state.value.target)
    }

    @Test
    fun disabled_smasCannotBeChosenOrGenerated_complaintAndApplicationWork() = runTest(dispatcher) {
        val vm = viewModel()
        advanceUntilIdle()
        vm.setTarget(Prompts.Target.SMAS)
        assertEquals(Prompts.Target.COMPLAINT, vm.state.value.target)
        vm.setTarget(Prompts.Target.APPLICATION)
        assertEquals(Prompts.Target.APPLICATION, vm.state.value.target)

        vm.setRaw(DocKind.RESPONSE, response)
        advanceUntilIdle()
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        vm.dismissResult()
        vm.setTarget(Prompts.Target.COMPLAINT)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(listOf(Prompts.Target.APPLICATION, Prompts.Target.COMPLAINT), metas.map { it.target })
    }

    @Test
    fun switchOffAndOnAgain_fromServer_withoutNewApk() = runTest(dispatcher) {
        val vm = viewModel()
        advanceUntilIdle()
        smas.value = false                                   // ME: иски в СМАС снова доступны
        advanceUntilIdle()
        assertFalse(vm.state.value.smasDisabled)
        vm.setTarget(Prompts.Target.SMAS)
        assertEquals(Prompts.Target.SMAS, vm.state.value.target)

        vm.setRaw(DocKind.RESPONSE, response)
        advanceUntilIdle()
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(Prompts.Target.SMAS, metas.single().target)

        vm.dismissResult()
        smas.value = true                                    // ME: снова на доработке
        advanceUntilIdle()
        assertTrue(vm.state.value.smasDisabled)
        assertEquals(Prompts.Target.COMPLAINT, vm.state.value.target)   // выбранный иск заменён жалобой
    }

    @Test
    fun updateChecker_readsAndStoresSmasDisabled() = runTest(dispatcher) {
        var stored: Boolean? = null
        var body = """{"versionCode": 10, "versionName": "1.0.9", "smasDisabled": false,
            "apkUrl": "https://khalen-k.com/kai/appk/K-Ai-APPK-v1.0.9.apk"}"""
        val checker = UpdateChecker(
            feed = VersionFeed { body },
            isOnline = { true },
            currentVersionCode = 10,
            lockStore = ServiceLockStore(emptyList(), 10),
            initialSmasDisabled = true,
            onSmasDisabled = { stored = it },
        )
        assertTrue(checker.smasDisabled.value)                         // до первого ответа — true
        assertEquals(UpdateCheckResult.UpToDate, checker.checkNow())
        assertFalse(checker.smasDisabled.value)
        assertEquals(false, stored)
        body = """{"versionCode": 10, "versionName": "1.0.9", "smasDisabled": true,
            "apkUrl": "https://khalen-k.com/kai/appk/K-Ai-APPK-v1.0.9.apk"}"""
        checker.checkNow()
        assertTrue(checker.smasDisabled.value)
        assertEquals(true, stored)
    }
}
