package com.khalenk.kai.appk.pii

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * v1.0.6: настоящая автоочистка (без подмен) — как двухэтапная очистка сайта: в результате не остаётся ни одного
 * исходного фрагмента ПДн. В v1.0.5 на Android автоочистка молча не срабатывала (кадастровое правило с «[:»
 * не компилировалось в ICU); здесь проверяется сам результат очистки на типовых текстах.
 */
class AutoCleanV106Test {

    private fun assertGone(text: String, vararg pii: String) {
        for (p in pii) assertFalse("осталось «$p» в: $text", text.contains(p, ignoreCase = true))
    }

    @Test
    fun ownName_inAllSixCases_andWithInitials_isRemoved() {
        val src = """
            Заявитель: Ахметов Ерлан Серикович.
            Ответ дан Ахметову Ерлану Сериковичу. Обращение Ахметова Ерлана Сериковича рассмотрено.
            Вызвать Ахметова Ерлана, беседа с Ахметовым Ерланом, сведения об Ахметове Ерлане.
            Исп. Ахметов Е.С., копия — Е. С. Ахметову; АХМЕТОВУ ЕРЛАНУ СЕРИКОВИЧУ.
        """.trimIndent()
        val r = PiiShredder.clean(src, "Ахметов Ерлан Серикович")
        assertGone(r.text, "Ахметов", "Ахметову", "Ахметовым", "Ахметове", "Ерлан", "Серикович", "Е.С.", "Е. С.")
        assertTrue(r.text.contains(PiiShredder.FIO))
    }

    @Test
    fun kazakhNames_withSuffixesAndCases_areRemoved() {
        val src = "Өтініш беруші: Жұмабаева Айгерім Серікқызы. Жауапқа қол қойған: Нұрғалиев Қайрат Бекұлы. " +
            "Орындаған: Сейтқали Ә.Б., тел. 8 (7172) 55-44-33"
        val r = PiiShredder.clean(src)
        assertGone(r.text, "Жұмабаева", "Айгерім", "Серікқызы", "Нұрғалиев", "Қайрат", "Бекұлы", "Сейтқали", "55-44-33")
    }

    @Test
    fun ownName_fromField_withKazakhLetters_isRemovedInCases() {
        val r = PiiShredder.clean("Ұсынылды: Жұмабаеваға Айгерімге. Жауап Жұмабаеваның атына.", "Жұмабаева Айгерім")
        assertGone(r.text, "Жұмабаева", "Айгерім")
    }

    @Test
    fun iinBinPhonesEmails_areRemoved() {
        val src = "ИИН 900101300123, БИН: 120340012345, ЖСН 850505400777. Тел.: +7 (701) 123-45-67, 87011234567, " +
            "+7 727 250 00 00. E-mail: erlan.a@mail.kz, info@akimat.gov.kz"
        val r = PiiShredder.clean(src)
        assertGone(r.text, "900101300123", "120340012345", "850505400777", "123-45-67", "87011234567", "250 00 00", "erlan.a@mail.kz", "info@akimat.gov.kz")
    }

    @Test
    fun addresses_areRemoved_inRussianAndKazakh() {
        val src = "Проживаю: Акмолинская область, Целиноградский район, село Косшы, улица Абая, дом 12, кв. 5. " +
            "Мекенжай: Астана қаласы, Республика даңғылы 24, 15 пәтер. Адрес: г. Алматы, мкр. Самал-2, д. 58, кв. 101."
        val r = PiiShredder.clean(src)
        assertGone(r.text, "улица Абая, дом 12", "кв. 5", "даңғылы 24", "15 пәтер", "Самал-2, д. 58", "кв. 101")
    }

    @Test
    fun caseAndCadastreNumbers_areRemoved() {
        val src = "Вх. № ЖТ-2026-0012345 от 12.03.2026, исх. № 3Т-Б-1234/2026. Кадастровый номер 21:320:045:123, " +
            "участок 01-011-022-333."
        val r = PiiShredder.clean(src)
        assertGone(r.text, "ЖТ-2026-0012345", "3Т-Б-1234", "21:320:045:123", "01-011-022-333")
    }

    @Test
    fun twoStageCleaning_isIdempotent_andKeepsLegalText() {
        val src = "Ответ акимата района по ст. 79 АППК РК: заявитель Ахметов Ерлан Серикович, ИИН 900101300123."
        val once = PiiShredder.clean(src, "Ахметов Ерлан")
        val twice = PiiShredder.clean(once.text, "Ахметов Ерлан")
        assertTrue(once.text, once.text.contains("ст. 79 АППК РК"))
        assertTrue(once.text, once.text.contains("акимата района"))
        assertGone(once.text, "Ахметов", "900101300123")
        assertTrue(twice.text == once.text)
    }
}
