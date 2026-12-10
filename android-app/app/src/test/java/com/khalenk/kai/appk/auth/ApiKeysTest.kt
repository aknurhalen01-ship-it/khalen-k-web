package com.khalenk.kai.appk.auth

import com.khalenk.kai.appk.ai.Credential
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/**
 * Мягкая валидация ключей (AIza… / AQ.…, 30–80 символов) и приоритет: личный → version.json → резервный.
 * Все ключи здесь синтетические — настоящие ключи в репозиторий не попадают.
 */
@RunWith(RobolectricTestRunner::class)
class ApiKeysTest {

    private val aiza39 = "AIza" + "B".repeat(35)
    private val aq = "AQ.Ab8" + "TestOnlyKey_0123456789-abcdefghijklmnopq"

    // ---------------------------------------------------------------- мягкая валидация
    @Test
    fun spacesAndLineBreaks_areTrimmedAutomatically() {
        assertEquals(aiza39, ApiKeys.normalize("   $aiza39 \n"))
        assertEquals(aiza39, ApiKeys.normalize("\t${aiza39.substring(0, 20)}\n${aiza39.substring(20)}  "))
        assertEquals(aq, ApiKeys.normalize(" <$aq> "))
        assertEquals(aq, ApiKeys.normalize("\"$aq\""))
    }

    @Test
    fun bothGoogleFormats_areAccepted() {
        assertTrue(ApiKeys.isValid(aiza39))
        assertTrue(ApiKeys.isValid(aq))
    }

    @Test
    fun lengthFrom30To80_noHardBindingTo39() {
        assertNull(ApiKeys.normalize("AIza" + "a".repeat(25))) // 29
        assertEquals(30, ApiKeys.normalize("AIza" + "a".repeat(26))!!.length)
        assertEquals(45, ApiKeys.normalize("AIza" + "a".repeat(41))!!.length)
        assertEquals(80, ApiKeys.normalize("AQ." + "a".repeat(77))!!.length)
        assertNull(ApiKeys.normalize("AQ." + "a".repeat(78))) // 81
    }

    @Test
    fun wrongPrefixOrCharacters_areRejected() {
        assertNull(ApiKeys.normalize(null))
        assertNull(ApiKeys.normalize(""))
        assertNull(ApiKeys.normalize("   "))
        assertNull(ApiKeys.normalize("sk-" + "a".repeat(40)))
        assertNull(ApiKeys.normalize("aiza" + "a".repeat(35)))
        assertNull(ApiKeys.normalize("AQ" + "a".repeat(35)))
        assertNull(ApiKeys.normalize("AIza" + "a".repeat(30) + "/?x=1"))
    }

    @Test
    fun keyIsFoundInsideCopiedText() {
        assertEquals(aiza39, ApiKeys.extract("Your API key: $aiza39 (copied)"))
        assertEquals(aq, ApiKeys.extract("ключ\n$aq\n"))
        assertNull(ApiKeys.extract("нет ключа"))
        assertNull(ApiKeys.extract(null))
    }

    // ---------------------------------------------------------------- поле publicApiKey в version.json
    @Test
    fun publicApiKeyField_isParsed() {
        assertEquals(PublicKeyField.Key(aq), PublicKeyField.parse("""{"versionCode":4,"publicApiKey":" $aq "}"""))
        assertEquals(PublicKeyField.Disabled, PublicKeyField.parse("""{"publicApiKey":""}"""))
        assertEquals(PublicKeyField.Disabled, PublicKeyField.parse("""{"publicApiKey":null}"""))
        assertEquals(PublicKeyField.Absent, PublicKeyField.parse("""{"versionCode":4}"""))
        assertEquals(PublicKeyField.Absent, PublicKeyField.parse("""{"publicApiKey":"not-a-key"}"""))
        assertEquals(PublicKeyField.Absent, PublicKeyField.parse("не JSON"))
        assertEquals(PublicKeyField.Absent, PublicKeyField.parse(null))
    }

    // ---------------------------------------------------------------- приоритет ключей
    private fun provider(personal: String?, remote: PublicKeyField, fallback: String) =
        CredentialProvider(personalKey = { personal }, remoteKey = { remote }, fallbackKey = fallback)

    private val remote = "AIza" + "R".repeat(35)
    private val fallback = "AQ." + "F".repeat(40)

    @Test
    fun personalKey_winsOverEverything() {
        assertEquals(Credential.ApiKey(aiza39, shared = false), provider(aiza39, PublicKeyField.Key(remote), fallback).resolve())
        assertEquals(KeySource.PERSONAL, provider(aiza39, PublicKeyField.Key(remote), fallback).source())
    }

    @Test
    fun withoutPersonalKey_publicApiKeyFromVersionJson_isUsed() {
        assertEquals(Credential.ApiKey(remote, shared = true), provider(null, PublicKeyField.Key(remote), fallback).resolve())
        assertEquals(KeySource.SHARED, provider(null, PublicKeyField.Key(remote), fallback).source())
    }

    @Test
    fun siteNeverAnswered_buildFallbackKeyIsUsed() {
        assertEquals(Credential.ApiKey(fallback, shared = true), provider(null, PublicKeyField.Absent, fallback).resolve())
    }

    @Test
    fun keyDisabledOnServer_noSharedKeyAtAll() {
        assertNull(provider(null, PublicKeyField.Disabled, fallback).resolve())
        assertEquals(KeySource.NONE, provider(null, PublicKeyField.Disabled, fallback).source())
        // личный ключ работает и при отключённом общем
        assertEquals(Credential.ApiKey(aiza39), provider(aiza39, PublicKeyField.Disabled, fallback).resolve())
    }

    @Test
    fun emptyFallback_andInvalidPersonal_meansNoKey() {
        assertNull(provider(null, PublicKeyField.Absent, "").resolve())
        assertNull(provider("мусор", PublicKeyField.Absent, "").resolve())
    }

    @Test
    fun keyIsNeverPrintedInToString() {
        assertFalse(Credential.ApiKey(aq, shared = true).toString().contains("AQ."))
    }
}
