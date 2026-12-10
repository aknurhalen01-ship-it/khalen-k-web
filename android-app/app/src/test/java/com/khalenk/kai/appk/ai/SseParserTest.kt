package com.khalenk.kai.appk.ai

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Разбор SSE-потока streamGenerateContent?alt=sse. */
@RunWith(RobolectricTestRunner::class)
class SseParserTest {

    private fun parseAll(body: String): List<SseChunk> {
        val p = SseParser()
        val out = body.split("\n").map { it.removeSuffix("\r") }.mapNotNull { p.feed(it) }.toMutableList()
        p.flush()?.let { out += it }
        return out
    }

    @Test
    fun chunks_areAssembledInOrder() {
        val answer = TestAnswers.inScope().toString()
        val chunks = parseAll(TestAnswers.sse(answer, parts = 5))
        val acc = SseParser.Assembler()
        chunks.forEach(acc::add)
        assertEquals(answer, acc.text)
        assertEquals("STOP", acc.finishReason)
    }

    @Test
    fun lastEventWithoutBlankLine_isNotLost() {
        val chunks = parseAll("data: {\"candidates\":[{\"content\":{\"parts\":[{\"text\":\"abc\"}]}}]}")
        assertEquals(listOf("abc"), chunks.map { it.text })
    }

    @Test
    fun commentsAndOtherFields_areIgnored_doneMarkerSkipped() {
        val chunks = parseAll(": keep-alive\nevent: message\nid: 1\ndata: {\"candidates\":[{\"content\":{\"parts\":[{\"text\":\"x\"}]}}]}\n\ndata: [DONE]\n\n")
        assertEquals(listOf("x"), chunks.map { it.text })
    }

    @Test
    fun thoughtParts_areNotPartOfAnswer() {
        val c = SseParser.parseEvent("{\"candidates\":[{\"content\":{\"parts\":[{\"text\":\"думаю\",\"thought\":true},{\"text\":\"ответ\"}]}}]}")
        assertEquals("ответ", c.text)
    }

    @Test
    fun errorEvent_insideStream() {
        val c = SseParser.parseEvent(TestAnswers.googleError(503, "UNAVAILABLE", "The model is overloaded."))
        assertNotNull(c.error)
        assertEquals(503, c.error!!.code)
        assertEquals("UNAVAILABLE", c.error!!.status)
        assertEquals("The model is overloaded.", c.error!!.message)
    }

    @Test
    fun blockReason_isReported() {
        val c = SseParser.parseEvent("{\"promptFeedback\":{\"blockReason\":\"SAFETY\"}}")
        assertEquals("SAFETY", c.blockReason)
        assertNull(c.error)
    }

    @Test
    fun malformedEvent_isAnErrorNotACrash() {
        val c = SseParser.parseEvent("{broken")
        assertEquals("MALFORMED_EVENT", c.error!!.status)
    }

    @Test
    fun httpErrorBody_googleJson_andPlainText() {
        val e = SseParser.errorBody(429, TestAnswers.googleError(429, "RESOURCE_EXHAUSTED", "Quota exceeded"))
        assertEquals(GeminiError(429, "RESOURCE_EXHAUSTED", "Quota exceeded"), e)
        assertEquals(GeminiError(502, "", ""), SseParser.errorBody(502, "<html>Bad gateway</html>"))
    }
}
