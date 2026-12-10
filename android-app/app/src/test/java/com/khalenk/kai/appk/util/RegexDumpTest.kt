package com.khalenk.kai.appk.util

import com.khalenk.kai.appk.ai.ResultFinalizer
import com.khalenk.kai.appk.pii.Masking
import com.khalenk.kai.appk.pii.PiiShredder
import java.io.File
import java.util.Base64
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Выгрузка всех выражений для проверки настоящим движком ICU (tools/icu-regex-check.ps1 компилирует их
 * системной библиотекой Windows icu.dll — тот же ICU4C, что в Android). Формат строки:
 * владелец, флаги Android (после фильтра), выражение в Base64 (UTF-8).
 */
class RegexDumpTest {

    @Test
    fun dumpAllPatternsForIcuCheck() {
        val all = linkedMapOf(
            "PiiShredder" to PiiShredder.allPatterns(),
                "Masking" to Masking.allPatterns(),
            "ResultFinalizer" to ResultFinalizer.allPatterns(),
        )
        val out = File("build/regex-dump/patterns.tsv").apply { parentFile.mkdirs() }
        val b64 = Base64.getEncoder()
        out.writeText(
            all.flatMap { (owner, list) ->
                list.map { "$owner\t${it.flags and Rx.ANDROID_FLAGS}\t${b64.encodeToString(it.compiledSource.toByteArray(Charsets.UTF_8))}" }
            }.joinToString("\n"),
            Charsets.UTF_8,
        )
        assertTrue(out.length() > 0)

        // Совпадения каждого выражения на образцах текста на JVM: скрипт сверяет их с ICU (одинаковое поведение).
        val pats = all.values.flatten()
        val cases = File("build/regex-dump/matches.tsv")
        cases.writeText(
            CORPUS.flatMapIndexed { ti, text ->
                pats.mapIndexed { pi, rx ->
                    val m = rx.matcher(text)
                    val found = ArrayList<String>()
                    while (m.find()) {
                        found += "${m.start()}-${m.end()}"
                        if (m.end() == m.start() && m.end() >= text.length) break
                    }
                    "$pi\t$ti\t${found.joinToString(",")}"
                }
            }.joinToString("\n"),
            Charsets.UTF_8,
        )
        File("build/regex-dump/corpus.tsv").writeText(
            CORPUS.joinToString("\n") { b64.encodeToString(it.toByteArray(Charsets.UTF_8)) },
            Charsets.UTF_8,
        )
    }

    companion object {
        /** Образцы: ФИО в падежах и с инициалами, казахские имена, ИИН, телефоны, адреса, номера, ссылки. */
        val CORPUS = listOf(
            "Заявитель: Ахметов Ерлан Серикович, ИИН 900101300123, тел. +7 701 123 45 67, e-mail erlan.a@mail.kz",
            "Ответ подписал заместитель акима Нұрғалиев Қайрат Бекұлы. Исп. Сейтқали Ә.Б., тел. 8 (7172) 55-44-33",
            "КАЗАХСТАН, Акмолинская область, Целиноградский район, село Косшы, улица Абая, дом 12, кв. 5",
            "Астана қаласы, Сарыарқа ауданы, Республика даңғылы 24, 15 пәтер. Өтініш беруші: Жұмабаева Айгерім",
            "Вх. № ЖТ-2026-0012345 от 12.03.2026 г. Кадастровый номер 21:320:045:123, БИН 120340012345",
            "АХМЕТОВУ ЕРЛАНУ СЕРИКОВИЧУ, с Ахметовым Е.С. и Е. С. Ахметовым; Ахметова Ерлана",
            "Уголовный кодекс РК, ЕРДР, приговор суда; Трудовой кодекс, зарплата; см. https://example.com/x и https://adilet.zan.kz/rus/docs/K2000000350",
            "Ð¿Ñ€Ð¸Ð¼ÐµÑ€ ñ ü — смешанный текст с неразрывным пробелом и цифрами ٣٤ и ２３",
        )
    }
}
