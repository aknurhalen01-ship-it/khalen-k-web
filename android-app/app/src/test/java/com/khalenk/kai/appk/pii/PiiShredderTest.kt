package com.khalenk.kai.appk.pii

import com.khalenk.kai.appk.pii.PiiShredder.ADDR
import com.khalenk.kai.appk.pii.PiiShredder.CADASTRE
import com.khalenk.kai.appk.pii.PiiShredder.CASE_NO
import com.khalenk.kai.appk.pii.PiiShredder.EMAIL
import com.khalenk.kai.appk.pii.PiiShredder.FIO
import com.khalenk.kai.appk.pii.PiiShredder.IIN
import com.khalenk.kai.appk.pii.PiiShredder.PHONE
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Обезличивание: перенос серверного pii.py + ФИО заявителя из поля «Ваше ФИО». */
class PiiShredderTest {

    private fun clean(text: String, own: String? = null) = PiiShredder.clean(text, own).text

    // ---------------------------------------------------------------- ФИО заявителя во всех 6 падежах
    @Test
    fun ownName_allSixCases_areRemoved() {
        val own = "Иванов Иван Иванович"
        val cases = listOf(
            "Заявление подал Иванов Иван Иванович.", // именительный
            "Ответ направлен в адрес Иванова Ивана Ивановича.", // родительный
            "Сообщаем Иванову Ивану Ивановичу следующее.", // дательный
            "Прошу уведомить Иванова Ивана Ивановича о решении.", // винительный
            "Обращение подписано Ивановым Иваном Ивановичем.", // творительный
            "Сведения об Иванове Иване Ивановиче проверены.", // предложный
        )
        for (text in cases) {
            val out = clean(text, own)
            assertFalse("осталось ФИО: $out", out.contains("Иван"))
            assertTrue(out, out.contains(FIO))
        }
    }

    @Test
    fun ownName_initials_bothOrders_areRemoved() {
        val own = "Иванов Иван Иванович"
        for (text in listOf("Исп. Иванов И.И., тел. отсутствует", "С уважением, И. И. Иванов", "Иванов И. ответил", "И.И.Иванов")) {
            val out = clean(text, own)
            assertFalse("осталось ФИО: $out", out.contains("Иванов"))
            assertTrue(out, out.contains(FIO))
        }
    }

    @Test
    fun ownName_doesNotTouchLowercaseWordsWithSameStem() {
        val out = clean("серия документов и динамика", "Серикова Динара")
        assertEquals("серия документов и динамика", out)
    }

    @Test
    fun ownName_kazakhCaseEndings_areRemoved() {
        val own = "Сапаров Ерлан Маратұлы"
        val out = clean("Сапаровқа жауап берілді. Ерланға хабарланды. Маратұлының өтініші.", own)
        assertFalse(out, out.contains("Сапаров"))
        assertFalse(out, out.contains("Ерлан"))
        assertFalse(out, out.contains("Маратұлы"))
    }

    // ---------------------------------------------------------------- ФИО без поля «Ваше ФИО» (автоправила сервера)
    @Test
    fun autoRules_patronymicAndInitials() {
        listOf(
            "Направляем Петрову Сергею Николаевичу ответ",
            "Исполнитель: Ахметова А.Б.",
            "Руководитель отдела А. Б. Ахметова",
            "Заявитель Нұрланов Асқар Серікұлы просит",
        ).forEach { text ->
            val out = clean(text)
            assertTrue("не скрыто: $out", out.contains(FIO))
        }
        assertFalse(clean("Направляем Петрову Сергею Николаевичу ответ").contains("Николаевич"))
        assertFalse(clean("Исполнитель: Ахметова А.Б.").contains("Ахметова"))
        assertFalse(clean("Руководитель отдела А. Б. Ахметова").contains("Ахметова"))
    }

    @Test
    fun stopList_officialNamesSurvive() {
        val text = "Административный процедурно-процессуальный кодекс Республики Казахстан"
        assertEquals(text, clean(text))
    }

    // ---------------------------------------------------------------- ИИН / БИН
    @Test
    fun iinAndBin_twelveDigits() {
        assertEquals("ИИН $IIN", clean("ИИН 900101300123"))
        assertEquals("БИН $IIN", clean("БИН 120340012345"))
        assertEquals("ИИН $IIN", clean("ИИН 900 101 300 123"))
        // 11 и 13 цифр — не ИИН
        assertFalse(clean("номер 90010130012").contains(IIN))
        assertFalse(clean("номер 9001013001234").contains(IIN))
    }

    // ---------------------------------------------------------------- телефоны РК
    @Test
    fun kazakhstanPhones_plus7and8() {
        assertEquals("звоните $PHONE", clean("звоните +7 701 123 45 67"))
        assertEquals("звоните $PHONE", clean("звоните 8707 123 4567"))
        assertEquals("звоните $PHONE", clean("звоните 87071234567"))
        assertEquals("звоните $PHONE", clean("звоните +7(727)250-11-22"))
        assertEquals("тел.: $PHONE", clean("тел.: 25-11-22"))
    }

    // ---------------------------------------------------------------- e-mail
    @Test
    fun email() {
        assertEquals("пишите на $EMAIL.", clean("пишите на test.user+kz@mail.kz."))
    }

    // ---------------------------------------------------------------- номера обращений и исходящих писем
    @Test
    fun appealAndOutgoingNumbers() {
        assertEquals("Обращение $CASE_NO рассмотрено", clean("Обращение ЖТ-2026-00123 рассмотрено"))
        assertEquals("Ответ на $CASE_NO", clean("Ответ на ЗТ-2026-0456789"))
        assertEquals("письмо $CASE_NO", clean("письмо исх. № 3-15/1234 от 12.03.2026"))
        assertEquals("Входящий $CASE_NO", clean("Входящий рег. № 01-12/77"))
        // номер закона и номер школы — не номер обращения
        assertTrue(clean("Закон РК № 94-V").contains("№ 94-V"))
        assertTrue(clean("школы № 45").contains("№ 45"))
    }

    // ---------------------------------------------------------------- адреса
    @Test
    fun addresses_russianChain() {
        val out = clean("Проживаю: г. Алматы, ул. Абая, д. 15, кв. 4.")
        assertTrue(out, out.contains(ADDR))
        assertFalse(out, out.contains("Абая"))
        assertFalse(out, out.contains("15"))
    }

    @Test
    fun addresses_kazakhStreet_andMicrodistrict() {
        val kz = clean("Мекенжайы: Абай көшесі, 15 үй")
        assertTrue(kz, kz.contains(ADDR))
        assertFalse(kz, kz.contains("Абай"))
        val ru = clean("мкр. Самал-2, дом 33")
        assertTrue(ru, ru.contains(ADDR))
        assertFalse(ru, ru.contains("Самал"))
    }

    @Test
    fun addresses_streetNamedAfterPerson_isAddressNotName() {
        val out = clean("проспект Абылай хана, 158")
        assertTrue(out, out.contains(ADDR))
        assertFalse(out, out.contains(FIO))
    }

    @Test
    fun addresses_postalAnchorWrappedOverLines() {
        val out = clean("КАЗАХСТАН, АЛМАТИНСКАЯ ОБЛАСТЬ,\nКАРАСАЙСКИЙ РАЙОН, Каскелен, УЛИЦА\nАбылай хана, 158, 4")
        assertTrue(out, out.contains(ADDR))
        assertFalse(out, out.contains("Каскелен"))
    }

    // ---------------------------------------------------------------- кадастровые номера (дополнение K-Ai)
    @Test
    fun cadastralNumbers() {
        assertTrue(clean("кадастровый номер 20-311-008-123").contains(CADASTRE))
        assertFalse(clean("кадастровый номер 20-311-008-123").contains("311"))
        assertEquals("участок $CADASTRE", clean("участок 20:311:008:123"))
    }

    @Test
    fun counts_areReported() {
        val r = PiiShredder.clean("ИИН 900101300123, тел. +7 701 123 45 67, e-mail a@b.kz")
        assertEquals(1, r.counts["iin"])
        assertEquals(1, r.counts["phone"])
        assertEquals(1, r.counts["email"])
        assertTrue(r.total >= 3)
    }
}
