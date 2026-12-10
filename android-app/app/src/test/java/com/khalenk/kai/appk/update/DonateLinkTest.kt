package com.khalenk.kai.appk.update

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Поле "donateUrl" в version.json: только непустая https-ссылка, иначе ссылка по умолчанию. */
@RunWith(RobolectricTestRunner::class)
class DonateLinkTest {

    private val default = "https://www.donationalerts.com/r/khalen_k"

    @Test
    fun defaultUrl_isDonationAlerts() {
        assertEquals(default, UpdateConfig.DEFAULT_DONATE_URL)
    }

    @Test
    fun httpsFromVersionJson_isUsed() {
        assertEquals("https://example.org/support", DonateLink.resolve("""{"versionCode":1,"donateUrl":"https://example.org/support"}"""))
        assertEquals("https://example.org/a", DonateLink.resolve("""{"donateUrl":"  https://example.org/a  "}"""))
    }

    /** v1.0.7: явно пустой donateUrl — сайт отключил поддержку, вкладка «Поддержать проект» скрывается. */
    @Test
    fun explicitlyEmpty_hidesDonate() {
        assertNull(DonateLink.resolve("""{"versionCode":1,"donateUrl":""}"""))
        assertNull(DonateLink.resolve("""{"donateUrl":"   "}"""))
    }

    @Test
    fun missingOrNotHttps_fallsBackToDefault() {
        listOf(
            """{"versionCode":1}""",
            """{"donateUrl":null}""",
            """{"donateUrl":"http://example.org/support"}""",
            """{"donateUrl":"javascript:alert(1)"}""",
            """{"donateUrl":"HTTPS://example.org"}""",
            """{"donateUrl":"https://"}""",
            """{"donateUrl":"https://user:pass@example.org"}""",
            """{"donateUrl":"https://example.org/a b"}""",
            """{"donateUrl":42}""",
            "не JSON",
            "",
        ).forEach { assertEquals(it, default, DonateLink.resolve(it)) }
        assertEquals(default, DonateLink.resolve(null))
    }
}
