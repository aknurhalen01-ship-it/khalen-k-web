package com.khalenk.kai.appk.ai

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Прямой вызов Gemini (MockWebServer вместо generativelanguage.googleapis.com) и цепочка моделей. */
@RunWith(RobolectricTestRunner::class)
class GeminiClientTest {

    private lateinit var server: MockWebServer
    private lateinit var client: GeminiClient
    private val meta = Prompts.Meta("акимат района", "01.02.2026", "01.03.2026", Prompts.Target.COMPLAINT, "")

    @Before
    fun setUp() {
        server = MockWebServer()
        server.start()
        client = GeminiClient(baseUrl = server.url("/").toString())
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private fun sseResponse(body: String) = MockResponse().setResponseCode(200).setHeader("Content-Type", "text/event-stream").setBody(body)

    private fun errorResponse(code: Int, status: String, message: String) =
        MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(TestAnswers.googleError(code, status, message))

    // ---------------------------------------------------------------- GeminiClient
    @Test
    fun success_streamIsAssembled_keyHeader_noKeyInUrl() = runTest {
        val answer = TestAnswers.inScope().toString()
        server.enqueue(sseResponse(TestAnswers.sse(answer, parts = 4)))
        val partials = ArrayList<String>()
        val text = client.stream("gemini-3.5-flash-lite", Credential.ApiKey("AIza-test-key-0000000000000000000000000"), JSONObject().put("a", 1)) { partials += it }
        assertEquals(answer, text)
        assertEquals(4, partials.size)
        assertEquals(answer, partials.last())
        val req = server.takeRequest()
        assertEquals("/v1beta/models/gemini-3.5-flash-lite:streamGenerateContent?alt=sse", req.path)
        assertEquals("AIza-test-key-0000000000000000000000000", req.getHeader("x-goog-api-key"))
        assertNull(req.getHeader("Authorization"))
        assertTrue(req.path!!.indexOf("AIza") < 0)
    }

    @Test
    fun appHeaders_allowRestrictingSharedKeyToThisApp() = runTest {
        val c = GeminiClient(
            baseUrl = server.url("/").toString(),
            appHeaders = mapOf("X-Android-Package" to "com.khalenk.kai.appk", "X-Android-Cert" to "910A839E"),
        )
        server.enqueue(sseResponse(TestAnswers.sse("{\"status\":\"out_of_scope\",\"area\":\"civil\"}", parts = 1)))
        c.stream("m", Credential.ApiKey("AQ.Ab8" + "x".repeat(40), shared = true), JSONObject()) {}
        val req = server.takeRequest()
        assertEquals("com.khalenk.kai.appk", req.getHeader("X-Android-Package"))
        assertEquals("910A839E", req.getHeader("X-Android-Cert"))
        assertEquals("AQ.Ab8" + "x".repeat(40), req.getHeader("x-goog-api-key"))
    }

    @Test
    fun engine_quota429_isMarkedForSharedLimitDialog() = runTest {
        server.enqueue(errorResponse(429, "RESOURCE_EXHAUSTED", "quota"))
        server.enqueue(errorResponse(429, "RESOURCE_EXHAUSTED", "quota"))
        try {
            AnalysisEngine(client, listOf("m1", "m2")).run(Credential.ApiKey("AQ.Ab8" + "x".repeat(40), shared = true), "a", "b", meta, "ru", {}, {})
            fail("ожидался AllModelsFailedException")
        } catch (e: AllModelsFailedException) {
            assertTrue(e.quotaExhausted)
            assertEquals(listOf(429, 429), e.httpCodes)
        }
    }

    @Test
    fun apiKey_goesInHeader_notInUrl() = runTest {
        server.enqueue(sseResponse(TestAnswers.sse("{\"status\":\"out_of_scope\",\"area\":\"civil\"}", parts = 1)))
        val key = "AIza" + "a".repeat(35)
        client.stream("m", Credential.ApiKey(key), JSONObject()) {}
        val req = server.takeRequest()
        assertEquals(key, req.getHeader("x-goog-api-key"))
        assertNull(req.getHeader("Authorization"))
        assertTrue(req.path!!.indexOf(key) < 0)
    }

    @Test
    fun httpErrors_401_403_429_500_areReportedAsIs() = runTest {
        val cases = listOf(
            Triple(401, "UNAUTHENTICATED", "Request had invalid authentication credentials."),
            Triple(403, "PERMISSION_DENIED", "Request had insufficient authentication scopes."),
            Triple(429, "RESOURCE_EXHAUSTED", "Resource has been exhausted (e.g. check quota)."),
            Triple(500, "INTERNAL", "An internal error has occurred."),
        )
        for ((code, status, message) in cases) {
            server.enqueue(errorResponse(code, status, message))
            try {
                client.stream("m", Credential.ApiKey("AIza-test-key-0000000000000000000000000"), JSONObject()) {}
                fail("ожидалась ошибка HTTP $code")
            } catch (e: GeminiHttpException) {
                assertEquals(code, e.httpCode)
                assertEquals(status, e.error.status)
                // текст Google не подменяется
                assertEquals(message, e.error.message)
                assertEquals(code == 401 || code == 403, e.isAuth)
            }
        }
    }

    @Test
    fun truncatedAnswer_isAnError() = runTest {
        server.enqueue(sseResponse(TestAnswers.sse("{\"status\":\"in_sc", parts = 1, finish = "MAX_TOKENS")))
        try {
            client.stream("m", Credential.ApiKey("AIza-test-key-0000000000000000000000000"), JSONObject()) {}
            fail("ожидалась ошибка")
        } catch (e: GeminiStreamException) {
            assertEquals("FINISH_MAX_TOKENS", e.reason)
        }
    }

    @Test
    fun errorEventInsideStream_isAnError() = runTest {
        server.enqueue(sseResponse("data: " + TestAnswers.googleError(503, "UNAVAILABLE", "overloaded") + "\n\n"))
        try {
            client.stream("m", Credential.ApiKey("AIza-test-key-0000000000000000000000000"), JSONObject()) {}
            fail("ожидалась ошибка")
        } catch (e: GeminiStreamException) {
            assertEquals("UNAVAILABLE", e.reason)
            assertEquals("overloaded", e.error!!.message)
        }
    }

    // ---------------------------------------------------------------- AnalysisEngine
    @Test
    fun engine_429and500_switchToNextModel() = runTest {
        server.enqueue(errorResponse(429, "RESOURCE_EXHAUSTED", "quota"))
        server.enqueue(errorResponse(500, "INTERNAL", "boom"))
        server.enqueue(sseResponse(TestAnswers.sse(TestAnswers.inScope().toString())))
        val engine = AnalysisEngine(client, listOf("m1", "m2", "m3"))
        val stages = ArrayList<Stage>()
        val out = engine.run(Credential.ApiKey("AIza-test-key-0000000000000000000000000"), "заявление", "ответ", meta, "ru", { stages += it }, {})
        assertTrue(out is AnalysisOutcome.Success)
        assertEquals("m3", (out as AnalysisOutcome.Success).model)
        assertEquals(listOf("m1", "m2", "m3"), (1..3).map { server.takeRequest().path!!.substringAfter("models/").substringBefore(':') })
        assertEquals(listOf(Stage.EXTRACT, Stage.QUALIFY, Stage.VERIFY, Stage.DONE), stages)
    }

    @Test
    fun engine_401_throwsAuthRequired_withoutTryingOtherModels() = runTest {
        server.enqueue(errorResponse(401, "UNAUTHENTICATED", "invalid"))
        val engine = AnalysisEngine(client, listOf("m1", "m2"))
        try {
            engine.run(Credential.ApiKey("AIza-test-key-0000000000000000000000000"), "a", "b", meta, "ru", {}, {})
            fail("ожидался AuthRequiredException")
        } catch (e: AuthRequiredException) {
            assertEquals(401, e.cause401or403.httpCode)
        }
        assertEquals(1, server.requestCount)
    }

    @Test
    fun engine_403_throwsAuthRequired() = runTest {
        server.enqueue(errorResponse(403, "PERMISSION_DENIED", "scopes"))
        try {
            AnalysisEngine(client, listOf("m1")).run(Credential.ApiKey("AIza-test-key-0000000000000000000000000"), "a", "b", meta, "ru", {}, {})
            fail("ожидался AuthRequiredException")
        } catch (e: AuthRequiredException) {
            assertEquals(403, e.cause401or403.httpCode)
        }
    }

    @Test
    fun engine_allModelsFail_honestAttemptList() = runTest {
        server.enqueue(errorResponse(429, "RESOURCE_EXHAUSTED", "quota"))
        server.enqueue(errorResponse(500, "INTERNAL", "boom"))
        try {
            AnalysisEngine(client, listOf("m1", "m2")).run(Credential.ApiKey("AIza-test-key-0000000000000000000000000"), "a", "b", meta, "ru", {}, {})
            fail("ожидался AllModelsFailedException")
        } catch (e: AllModelsFailedException) {
            assertEquals(2, e.attempts.size)
            assertTrue(e.attempts[0], e.attempts[0].startsWith("m1: HTTP 429 RESOURCE_EXHAUSTED"))
            assertTrue(e.attempts[1], e.attempts[1].startsWith("m2: HTTP 500 INTERNAL"))
        }
    }

    @Test
    fun engine_invalidJson_nextModel() = runTest {
        server.enqueue(sseResponse(TestAnswers.sse("это не JSON", parts = 1)))
        server.enqueue(sseResponse(TestAnswers.sse("{\"status\":\"out_of_scope\",\"area\":\"criminal\"}", parts = 1)))
        val out = AnalysisEngine(client, listOf("m1", "m2")).run(Credential.ApiKey("AIza-test-key-0000000000000000000000000"), "a", "b", meta, "ru", {}, {})
        assertEquals(AnalysisOutcome.OutOfScope("criminal", "m2"), out)
    }
}
