package com.khalenk.kai.appk.ui

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

/**
 * v1.0.8: единый бренд «K-Ai APPK (ИИ-анализатор отписок)» на трёх языках — в шапке и заголовке экрана разбора
 * приложения и в меню / заголовке khalen-k.com (снимок ключей i18n.js сайта: resources/server/site_brand.json).
 */
@RunWith(RobolectricTestRunner::class)
class BrandingTest {

    private val folders = mapOf("ru" to "values", "kk" to "values-kk", "en" to "values-en")

    private fun strings(lang: String): Map<String, String> {
        val file = File("src/main/res/${folders.getValue(lang)}/strings.xml")
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(file)
        val nodes = doc.getElementsByTagName("string")
        return (0 until nodes.length).associate { i ->
            val e = nodes.item(i) as org.w3c.dom.Element
            e.getAttribute("name") to e.textContent
        }
    }

    private val site: JSONObject by lazy {
        JSONObject(javaClass.classLoader!!.getResource("server/site_brand.json")!!.readText())
    }

    private fun site(key: String, lang: String) = site.getJSONObject(key).getString(lang)

    private val expectedScreenTitle = mapOf(
        "ru" to "K-Ai APPK — ИИ-анализатор отписок (АППК РК)",
        "kk" to "K-Ai APPK — Жауаптарды ЖИ-талдағыш (ҚР ӘРПК)",
        "en" to "K-Ai APPK — AI Response Analyzer (APPC RK)",
    )

    @Test
    fun analyzerScreenTitle_isUnifiedOnAllLanguages() {
        for (lang in folders.keys) {
            val s = strings(lang)
            val hero = s.getValue("law_title") + " " + s.getValue("law_title_code")
            assertEquals(lang, expectedScreenTitle.getValue(lang), hero)
            assertEquals(lang, expectedScreenTitle.getValue(lang), s.getValue("analyzer_title"))
        }
    }

    @Test
    fun headerBrand_matchesSiteNavigation() {
        for (lang in folders.keys) {
            val s = strings(lang)
            assertEquals(lang, "K-Ai APPK", s.getValue("app_name"))
            assertEquals(lang, site("nav.lawyerShort", lang), s.getValue("app_name"))
            assertEquals(lang, site("nav.lawyer", lang), s.getValue("app_name") + " " + s.getValue("brand_tagline"))
        }
    }

    @Test
    fun screenTitle_matchesSiteHeading() {
        for (lang in folders.keys) assertEquals(lang, site("law.title", lang), strings(lang).getValue("law_title"))
        for (lang in listOf("ru", "en")) assertEquals(lang, site("law.titleCode", lang), strings(lang).getValue("law_title_code"))
    }

    @Test
    fun noBareLegacyTitlesLeft() {
        for (lang in folders.keys) {
            val s = strings(lang)
            for (key in listOf("law_title", "analyzer_title")) {
                assertTrue("$lang/$key без бренда K-Ai APPK", s.getValue(key).startsWith("K-Ai APPK — "))
            }
        }
    }
}
