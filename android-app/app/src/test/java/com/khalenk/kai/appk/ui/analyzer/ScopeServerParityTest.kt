package com.khalenk.kai.appk.ui.analyzer

import android.content.Context
import android.content.res.Configuration
import com.khalenk.kai.appk.R
import com.khalenk.kai.appk.ai.AnalysisOutcome
import com.khalenk.kai.appk.ai.Credential
import com.khalenk.kai.appk.ai.Prompts
import com.khalenk.kai.appk.ai.ResultFinalizer
import com.khalenk.kai.appk.ai.TestAnswers
import com.khalenk.kai.appk.auth.CredentialSource
import com.khalenk.kai.appk.data.AnalysisEntity
import com.khalenk.kai.appk.pdf.PdfText
import java.util.Locale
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
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment

/**
 * Тематика 1-в-1 с khalen-k.com (backend/gemini.py + app.py + messages.py, сверено по SSH только чтением):
 *  • земельные, трудовые, налоговые, уголовные, КоАП и гражданские споры отсекает МОДЕЛЬ по ПРАВИЛУ №1
 *    системного промпта («out_of_scope» + area) — на сервере нет строкового предфильтра;
 *  • при out_of_scope сервер не делает разбор и ничего не сохраняет, а показывает notice =
 *    scope_area_<area> + " " + law_out_of_scope (эталон — test/resources/server/scope_messages.json);
 *  • административный спор по АППК РК (отписка, бездействие госоргана) уходит в Gemini и разбирается.
 */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
class ScopeServerParityTest {

    private val dispatcher = UnconfinedTestDispatcher()
    private val saved = ArrayList<AnalysisEntity>()
    private val sent = ArrayList<Pair<String, String>>()
    private var answer: (String) -> AnalysisOutcome = { error("ответ не задан") }

    private val env = object : AnalyzerEnvironment {
        override val lang = "ru"
        override val locked: StateFlow<Boolean> = MutableStateFlow(false)
        override val cleanDispatcher: CoroutineDispatcher = dispatcher
    }

    private fun viewModel() = AnalyzerViewModel(
        runner = { _, application, response, _, _, _, _ ->
            sent += application to response
            answer(application)
        },
        credentials = CredentialSource { Credential.ApiKey("AIza-test-key-0000000000000000000000000") },
        archive = { saved += it },
        pdf = { _, _ -> PdfText.Encrypted },
        env = env,
    )

    private val server: JSONObject by lazy {
        val stream = javaClass.classLoader!!.getResourceAsStream("server/scope_messages.json")
            ?: throw AssertionError("нет эталона server/scope_messages.json")
        JSONObject(stream.bufferedReader(Charsets.UTF_8).use { it.readText() })
    }

    private fun ctx(lang: String): Context {
        val base = RuntimeEnvironment.getApplication()
        val cfg = Configuration(base.resources.configuration).apply { setLocale(Locale(lang)) }
        return base.createConfigurationContext(cfg)
    }

    /** То, что показывает приложение: как f"{area} {tr('law_out_of_scope')}" в app.py. */
    private fun appNotice(area: String?, lang: String): String {
        val c = ctx(lang)
        return c.getString(outOfScopeRes(area)) + " " + c.getString(R.string.scope_text)
    }

    private fun serverNotice(area: String?, lang: String): String {
        val key = if (area in Prompts.AREAS) "scope_area_$area" else "scope_area_other"
        return server.getJSONObject(key).getString(lang) + " " + server.getJSONObject("law_out_of_scope").getString(lang)
    }

    @Before
    fun setUp() {
        Dispatchers.setMain(dispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun outOfScopeNotice_equalsServer_forEveryArea_inAllThreeLanguages() {
        for (lang in listOf("ru", "kk", "en")) {
            for (area in Prompts.AREAS + listOf(null, "none")) {
                assertEquals("$lang/$area", serverNotice(area, lang), appNotice(area, lang))
            }
        }
    }


    @Test
    fun areaOf_isLikeServerArea_lowercasedAndOnlyFromAreas() {
        assertEquals("land", ResultFinalizer.areaOf(JSONObject().put("status", "out_of_scope").put("area", " LAND ")))
        assertNull(ResultFinalizer.areaOf(JSONObject().put("status", "out_of_scope").put("area", "none")))
        assertNull(ResultFinalizer.areaOf(JSONObject().put("status", "out_of_scope").put("area", "family")))
    }

    /** Земельный, трудовой, налоговый, уголовный спор: модель вернула out_of_scope — нет разбора, нет записи в архиве. */
    @Test
    fun landLabourTaxCriminal_areBlockedByModelAnswer_nothingSaved() = runTest(dispatcher) {
        val cases = listOf(
            "land" to "Сосед передвинул забор на мой участок и построил сарай на моей земле, прошу вернуть границы участка.",
            "labour" to "Меня незаконно уволили с работы и третий месяц не выплачивают зарплату и отпускные.",
            "tax" to "Налоговая заблокировала счёт моего ИП из-за начисленного налога, прошу отменить блокировку.",
            "criminal" to "Перевёл деньги мошеннику за телефон, написал заявление в полицию, вора не ищут.",
        )
        for ((area, text) in cases) {
            answer = { AnalysisOutcome.OutOfScope(area, "m1") }
            val vm = viewModel()
            vm.setRaw(DocKind.APPLICATION, text)
            advanceUntilIdle()
            vm.setConsent(true)
            vm.analyze()
            advanceUntilIdle()
            val run = vm.state.value.run
            assertTrue("$area: $run", run is RunState.OutOfScope)
            assertEquals(area, (run as RunState.OutOfScope).area)
            assertEquals(serverNotice(area, "ru"), appNotice(run.area, "ru"))
        }
        assertEquals("решение о тематике принимает модель — каждый текст ушёл в Gemini", 4, sent.size)
        assertEquals("при out_of_scope ничего не сохраняется (как doc_id = None на сервере)", 0, saved.size)
    }

    /** Допустимый административный спор по АППК РК — проходит в Gemini и разбирается полностью. */
    @Test
    fun appcDisputeWithAkimat_passesToGemini_andIsAnalysed() = runTest(dispatcher) {
        answer = { AnalysisOutcome.Success(ResultFinalizer.finalize(TestAnswers.inScope(), "ru"), "m1", "{}") }
        val vm = viewModel()
        vm.setRaw(DocKind.APPLICATION, "Просил акимат района установить освещение во дворе и отремонтировать детскую площадку.")
        vm.setRaw(DocKind.RESPONSE, "Ваше обращение рассмотрено. Вопрос будет рассмотрен при наличии бюджетных средств в следующем году.")
        advanceUntilIdle()
        vm.setConsent(true)
        vm.analyze()
        advanceUntilIdle()
        assertEquals(1, sent.size)
        assertTrue(vm.state.value.run is RunState.Done)
        assertEquals(1, saved.size)
    }
}
