package com.khalenk.kai.appk.ai

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/**
 * v1.0.7 — тематика как на khalen-k.com: на сервере нет строкового предфильтра, «out_of_scope» выносит только
 * модель (ПРАВИЛО №1 системного промпта). Любое обращение, в том числе земельное и с «опасными» словами,
 * доходит до запроса в Gemini с серверным промптом; постобработка — как finalize() сервера.
 */
@RunWith(RobolectricTestRunner::class)
class ScopeSyncTest {

    private lateinit var server: MockWebServer
    private lateinit var engine: AnalysisEngine
    private val key = Credential.ApiKey("AIza-test-key-0000000000000000000000000")

    @Before
    fun setUp() {
        server = MockWebServer()
        server.start()
        engine = AnalysisEngine(GeminiClient(baseUrl = server.url("/").toString()), listOf("m1", "m2"))
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private fun ok(answer: JSONObject = TestAnswers.inScope()) = MockResponse().setResponseCode(200)
        .setHeader("Content-Type", "text/event-stream").setBody(TestAnswers.sse(answer.toString()))

    private fun meta(app: String, resp: String, target: Prompts.Target = Prompts.Target.COMPLAINT) =
        Prompts.Meta("акимат района", "", "", target, Prompts.scenarioOf(app, resp, target))

    /** Отправляет разбор и возвращает тело запроса, ушедшего в Gemini. */
    private suspend fun sendAndCapture(app: String, resp: String, target: Prompts.Target = Prompts.Target.COMPLAINT): Pair<AnalysisOutcome, JSONObject> {
        server.enqueue(ok())
        val stages = ArrayList<Stage>()
        val out = engine.run(key, app, resp, meta(app, resp, target), "ru", { stages += it }, {})
        assertEquals("запрос в Gemini должен уйти", 1, server.requestCount)
        assertEquals(listOf(Stage.EXTRACT, Stage.QUALIFY, Stage.VERIFY, Stage.DONE), stages)
        return out to JSONObject(server.takeRequest().body.readUtf8())
    }

    private fun systemOf(body: JSONObject) =
        body.getJSONObject("systemInstruction").getJSONArray("parts").getJSONObject(0).getString("text")

    private fun userOf(body: JSONObject) =
        body.getJSONArray("contents").getJSONObject(0).getJSONArray("parts").getJSONObject(0).getString("text")

    @Test
    fun akimatLandRefusal_reachesGemini_withServerPromptAndParams() = runTest {
        val app = "Подал в акимат заявление о предоставлении земельного участка под ИЖС по Земельному кодексу РК."
        val resp = "Земельная комиссия рассмотрела ваше заявление. В предоставлении земельного участка отказано в связи " +
            "с отсутствием возможности."
        val (out, body) = sendAndCapture(app, resp)
        assertTrue(out is AnalysisOutcome.Success)
        assertEquals(Prompts.systemPrompt(meta(app, resp), "ru"), systemOf(body))
        assertFalse(systemOf(body).contains("БЕЗУСЛОВНАЯ РАМКА"))
        assertEquals(Prompts.userPrompt(app, resp, meta(app, resp)), userOf(body))
        val g = body.getJSONObject("generationConfig")
        assertEquals(0.0, g.getDouble("temperature"), 0.0)
        assertEquals(0.1, g.getDouble("topP"), 0.0)
        assertEquals(1, g.getInt("topK"))
        assertEquals(8192, g.getInt("maxOutputTokens"))
        assertEquals("application/json", g.getString("responseMimeType"))
        assertFalse(g.has("candidateCount"))
    }

    @Test
    fun landInactionAndPrivateLandWords_areNotBlockedLocally() = runTest {
        sendAndCapture("Акимат третий месяц не рассматривает моё заявление на землю, сроки по АППК РК нарушены.", "")
    }

    @Test
    fun neighbourBoundaryWording_isDecidedByModel_notByPhone() = runTest {
        sendAndCapture(
            "Сосед передвинул забор, акимат не отвечает на мою жалобу о самовольном захвате и не проводит проверку.",
            "Ваше обращение рассмотрено, вопрос о границах участка разрешается в судебном порядке.",
        )
    }

    @Test
    fun textsWithCodesAndPoliceWords_areNotBlockedLocally() = runTest {
        sendAndCapture(
            "Полиция переслала моё обращение в акимат не по компетенции; в ответе упомянуты УК РК, Трудовой и Налоговый кодекс.",
            "Ваше обращение рассмотрено. Сообщаем, что вопрос будет рассмотрен при наличии бюджетных средств.",
        )
    }

    @Test
    fun firstApplication_fromScratch_reachesGemini() = runTest {
        val app = "Прошу акимат района установить детскую площадку и освещение во дворе дома."
        val (_, body) = sendAndCapture(app, "", Prompts.Target.APPLICATION)
        assertTrue(userOf(body).contains("ОПИСАНИЕ СИТУАЦИИ / ИСХОДНОЕ ЗАЯВЛЕНИЕ"))
        assertTrue(userOf(body).contains("(ответа госоргана нет)"))
    }

    @Test
    fun modelOutOfScope_isTheOnlyRefusal() = runTest {
        server.enqueue(ok(JSONObject().put("status", "out_of_scope").put("area", "labour")))
        val out = engine.run(key, "Незаконное увольнение, прошу восстановить на работе.", "", meta("x", ""), "ru", {}, {})
        assertEquals(AnalysisOutcome.OutOfScope("labour", "m1"), out)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun http400_switchesToNextModel_likeServer() = runTest {
        server.enqueue(MockResponse().setResponseCode(400).setBody(TestAnswers.googleError(400, "INVALID_ARGUMENT", "bad")))
        server.enqueue(ok())
        val out = engine.run(key, "Прошу установить освещение во дворе дома.", "", meta("x", ""), "ru", {}, {})
        assertTrue(out is AnalysisOutcome.Success)
        assertEquals("m2", (out as AnalysisOutcome.Success).model)
    }

    /** finalize() как на сервере: отбрасываются только иностранные акты и Уголовный кодекс; ссылки — только adilet. */
    @Test
    fun finalize_matchesServer_dropsOnlyForeignAndCriminalActs() {
        fun art(act: String, art: String, url: String = "") =
            JSONObject().put("act_name", act).put("article", art).put("violation_reason", "основание").put("adilet_url", url)
        val obj = TestAnswers.inScope().put(
            "articles",
            JSONArray()
                .put(art("Уголовный кодекс Республики Казахстан", "ст. 361"))
                .put(art("Федеральный закон РФ № 59-ФЗ", "ст. 10"))
                .put(art("Земельный кодекс Республики Казахстан", "ст. 43", "https://adilet.zan.kz/rus/docs/K030000442_"))
                .put(art("Административный процедурно-процессуальный кодекс РК", "ст. 91", "https://example.com"))
                .put(art("Закон РК «О доступе к информации»", "ст. 11", "https://online.zakon.kz/x")),
        ).put("draft_document", "Жалоба. См. ст. 190 УК РК.")
        val r = ResultFinalizer.finalize(obj, "ru")
        assertEquals(listOf("ст. 43", "ст. 91", "ст. 11"), r.articles.map { it.article })
        assertEquals("https://adilet.zan.kz/rus/docs/K030000442_", r.articles[0].adiletUrl)
        assertEquals(Prompts.ADILET_RU, r.articles[1].adiletUrl)
        assertTrue(r.articles[2].adiletUrl.startsWith("https://adilet.zan.kz/rus/search/docs/fulltext="))
        assertEquals("risk", r.checks.first { it.check == "wording_risk" }.status)
        assertTrue(r.draftDocument.startsWith(Prompts.SERVICE_LINE.getValue("ru")))
    }
}
