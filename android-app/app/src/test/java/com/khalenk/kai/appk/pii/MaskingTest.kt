package com.khalenk.kai.appk.pii

import com.khalenk.kai.appk.pii.Masking.MASK
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** «Скрывать касанием», «Скрыть выделенное», «Скрыть фразу везде». */
class MaskingTest {

    @Test
    fun tap_hidesWord_andSecondTapRestoresIt() {
        val tokens = Masking.tokenize("Ответ подписал Ержанов, исполнитель")
        val i = tokens.indexOf("Ержанов")
        val masked = Masking.toggle(tokens, emptySet(), i)
        assertEquals("Ответ подписал $MASK, исполнитель", Masking.tapText(tokens, masked))
        val restored = Masking.toggle(tokens, masked, i)
        assertEquals("Ответ подписал Ержанов, исполнитель", Masking.tapText(tokens, restored))
    }

    @Test
    fun tap_neighbouringWordsMergeIntoOneMask() {
        val tokens = Masking.tokenize("гражданка Ахметова Айгерим пришла")
        val masked = setOf(tokens.indexOf("Ахметова"), tokens.indexOf("Айгерим"))
        assertEquals("гражданка $MASK пришла", Masking.tapText(tokens, masked))
    }

    @Test
    fun tap_labelsAndSpacesCannotBeToggled() {
        val tokens = Masking.tokenize("[ИИН_СКРЫТО] и текст")
        assertEquals("[ИИН_СКРЫТО]", tokens[0])
        assertEquals(emptySet<Int>(), Masking.toggle(tokens, emptySet(), 0))
        assertEquals(emptySet<Int>(), Masking.toggle(tokens, emptySet(), 1))
    }

    @Test
    fun tokenize_keepsEmailsAndNumbersWhole() {
        val tokens = Masking.tokenize("пишите a.b@mail.kz или 12/3")
        assertEquals(true, tokens.contains("a.b@mail.kz"))
        assertEquals(true, tokens.contains("12/3"))
        assertEquals("пишите a.b@mail.kz или 12/3", tokens.joinToString(""))
    }

    @Test
    fun hidePhrase_everywhere_caseInsensitive() {
        val (out, n) = Masking.hidePhrase("ТОО «Береке» и тоо «береке» ответили", "ТОО «Береке»")
        assertEquals("$MASK и $MASK ответили", out)
        assertEquals(2, n)
    }

    @Test
    fun hidePhrase_inBothDocuments() {
        val app = "Я, жилец дома Қарлығаш, прошу"
        val resp = "Жильцу дома Қарлығаш сообщаем"
        val phrase = "дома Қарлығаш"
        assertEquals("Я, жилец $MASK, прошу", Masking.hidePhrase(app, phrase).first)
        assertEquals("Жильцу $MASK сообщаем", Masking.hidePhrase(resp, phrase).first)
    }

    @Test
    fun hidePhrase_regexCharsAreLiteral() {
        val (out, n) = Masking.hidePhrase("сумма (1+1)*2 и 11112", "(1+1)*2")
        assertEquals("сумма $MASK и 11112", out)
        assertEquals(1, n)
    }

    @Test
    fun hideRange_selection() {
        assertEquals("Ответ $MASK дан", Masking.hideRange("Ответ Ержанову дан", 6, 14))
        assertNull(Masking.hideRange("Ответ", 2, 2))
        assertNull(Masking.hideRange("a   b", 1, 4))
    }

    @Test
    fun countMasks() {
        assertEquals(2, Masking.countMasks("$MASK и $MASK"))
    }
}
