package com.khalenk.kai.appk.ai

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Валидатор ссылок adilet.zan.kz, фильтр уголовных норм, маркировка ИИ. */
@RunWith(RobolectricTestRunner::class)
class AdiletValidatorTest {

    @Test
    fun appc_alwaysCanonicalUrlInUserLanguage() {
        assertEquals(Prompts.ADILET_RU, ResultFinalizer.adiletUrl("https://example.com/x", "АППК РК", "ru"))
        assertEquals(Prompts.ADILET_KZ, ResultFinalizer.adiletUrl("", "ӘРПК", "kk"))
        assertEquals(Prompts.ADILET_EN, ResultFinalizer.adiletUrl("https://adilet.zan.kz/rus/docs/K2000000350", "", "en"))
    }

    @Test
    fun correctAdiletDocumentLink_isKept() {
        val url = "https://adilet.zan.kz/rus/docs/Z1500000401"
        assertEquals(url, ResultFinalizer.adiletUrl(url, "Закон РК «О доступе к информации»", "ru"))
        assertEquals("https://adilet.zan.kz/kaz/docs/Z010000148_", ResultFinalizer.adiletUrl("https://adilet.zan.kz/kaz/docs/Z010000148_/", "Закон", "kk"))
    }

    @Test
    fun foreignDomains_areReplacedWithAdiletSearch() {
        val act = "Закон РК «О местном государственном управлении и самоуправлении»"
        listOf(
            "https://online.zakon.kz/Document/?doc_id=1",
            "https://www.consultant.ru/document/cons_doc_LAW_1/",
            "http://adilet.zan.kz.evil.com/rus/docs/Z1500000401",
            "https://adilet.zan.kz/rus/docs/Z1500000401?x=1",
            "https://user@adilet.zan.kz/rus/docs/Z1500000401",
            "https://adilet.zan.kz:8443/rus/docs/Z1500000401",
            "не ссылка",
        ).forEach { bad ->
            val out = ResultFinalizer.adiletUrl(bad, act, "ru")
            assertTrue("не заменено: $bad -> $out", out.startsWith("https://adilet.zan.kz/rus/search/docs/fulltext="))
        }
    }

    @Test
    fun criminalCode_isBlocked_andWordingRiskRaised() {
        val obj = validAnswer(
            articles = JSONArray()
                .put(article("Уголовный кодекс Республики Казахстан", "ст. 174 УК РК", "разжигание", "https://adilet.zan.kz/rus/docs/K1400000226"))
                .put(article("Административный процедурно-процессуальный кодекс РК", "ст. 79", "нет мотивировки", "https://example.com"))
                .put(article("Федеральный закон РФ № 59-ФЗ", "ст. 10", "срок", "https://consultant.ru")),
            draft = "Прошу привлечь по ст. 174 УК РК должностное лицо.",
        )
        val r = ResultFinalizer.finalize(obj, "ru")
        assertEquals(1, r.articles.size)
        assertEquals("ст. 79", r.articles[0].article)
        assertEquals(Prompts.ADILET_RU, r.articles[0].adiletUrl)
        val wording = r.checks.first { it.check == "wording_risk" }
        assertEquals("risk", wording.status)
        assertTrue(wording.finding.contains("уголовный закон"))
    }

    /** v1.0.7 — как finalize() сервера: отбрасывается только уголовный блок (УПК), ТК/НК/ЗК/ГПК остаются; ссылки — только adilet. */
    @Test
    fun onlyCriminalCodesAreExcluded_likeServer_andOnlyAdiletLinksRemain() {
        val obj = validAnswer(
            articles = JSONArray()
                .put(article("УПК РК", "ст. 180", "x", "https://adilet.zan.kz/rus/docs/K1400000231"))
                .put(article("Трудовой кодекс РК", "ст. 52", "x", "https://adilet.zan.kz/rus/docs/K1500000414"))
                .put(article("Налоговый кодекс РК", "ст. 140", "x", "https://online.zakon.kz/x"))
                .put(article("Земельный кодекс РК", "ст. 43", "x", "https://adilet.zan.kz/rus/docs/K030000442_"))
                .put(article("Гражданский процессуальный кодекс РК", "ст. 148", "x", "https://adilet.zan.kz/rus/docs/K1500000377"))
                .put(article("Закон РК «О доступе к информации»", "ст. 11", "x", "https://zakon.kz/doc/2"))
                .put(article("АППК РК", "ст. 80", "x", "https://adilet.zan.kz/rus/docs/K2000000350")),
        )
        val r = ResultFinalizer.finalize(obj, "ru")
        assertEquals(listOf("ст. 52", "ст. 140", "ст. 43", "ст. 148", "ст. 11", "ст. 80"), r.articles.map { it.article })
        for (a in r.articles) assertTrue(a.adiletUrl, a.adiletUrl.startsWith("https://adilet.zan.kz/"))
        assertEquals("https://adilet.zan.kz/rus/docs/K030000442_", r.articles[2].adiletUrl)
        assertTrue(r.articles[1].adiletUrl.startsWith("https://adilet.zan.kz/rus/search/docs/fulltext="))
        assertTrue(r.articles[4].adiletUrl.startsWith("https://adilet.zan.kz/rus/search/docs/fulltext="))
        assertEquals(Prompts.ADILET_RU, r.articles[5].adiletUrl)
    }

    @Test
    fun draft_firstLineIsAiMarking_andSignatureLinesRemoved() {
        val obj = validAnswer(draft = "В акимат района\n\nЖАЛОБА\nТекст жалобы.\n\nДата: ________\nПодпись: ________")
        val draft = ResultFinalizer.finalize(obj, "ru").draftDocument
        assertTrue(draft.startsWith(Prompts.SERVICE_LINE.getValue("ru")))
        assertFalse(draft, draft.contains("Подпись"))
        assertFalse(draft, draft.contains("Дата:"))
    }

    @Test
    fun skippedCheck_isNotChecked_neverOk() {
        val r = ResultFinalizer.finalize(validAnswer(), "ru")
        assertEquals(Prompts.CHECKS, r.checks.map { it.check })
        assertEquals("not_checked", r.checks.first { it.check == "pretrial" }.status)
    }

    @Test
    fun outOfScope_isParsed() {
        val parsed = ResultFinalizer.parse("""{"status":"out_of_scope","area":"criminal"}""", "ru")
        assertEquals(ParsedAnswer.OutOfScope("criminal"), parsed)
    }

    @Test
    fun invalidAnswer_isRejected() {
        assertEquals(null, ResultFinalizer.parse("not json", "ru"))
        assertEquals(null, ResultFinalizer.parse("""{"status":"in_scope","analysis":""}""", "ru"))
    }

    @Test
    fun modelOutput_isScrubbedForPii() {
        val obj = validAnswer(draft = "Заявитель: Иванов И.И., ИИН 900101300123")
        val draft = ResultFinalizer.finalize(obj, "ru").draftDocument
        assertFalse(draft, draft.contains("900101300123"))
        assertFalse(draft, draft.contains("Иванов"))
    }

    // ---------------------------------------------------------------- помощники
    private fun article(act: String, art: String, why: String, url: String) =
        JSONObject().put("act_name", act).put("article", art).put("violation_reason", why).put("adilet_url", url)

    private fun validAnswer(
        articles: JSONArray = JSONArray().put(article("АППК РК", "ст. 79", "не мотивирован", "")),
        draft: String = "Жалоба",
    ): JSONObject = JSONObject()
        .put("status", "in_scope")
        .put("area", "none")
        .put("subject", "Освещение двора")
        .put("demand_matrix", JSONArray().put(JSONObject().put("demand", "Установить фонари").put("response", "Нет бюджета").put("verdict", "formal")))
        .put(
            "checks",
            JSONArray()
                .put(JSONObject().put("check", "competence").put("status", "ok").put("finding", "Подписал аким"))
                .put(JSONObject().put("check", "wording_risk").put("status", "ok").put("finding", "")),
        )
        .put("classification", JSONObject().put("category", "Отписка (ст. 79 АППК РК)").put("branch", "Административное право").put("adilet_section", "Глава 8"))
        .put("analysis", "Ответ формальный.")
        .put("articles", articles)
        .put("draft_document", draft)
}
