package com.khalenk.kai.appk.update

import java.io.IOException
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Остановка только по явному "serviceStatus": "stopped"; недоступность сервера не блокирует никогда. */
@RunWith(RobolectricTestRunner::class)
class ServiceLockTest {

    private class MemorySlot(override val name: String) : LockSlot {
        var value: String? = null
        override suspend fun read(): String? = value
        override suspend fun write(marker: String) { value = marker }
        override suspend fun clear() { value = null }
    }

    private class BrokenSlot : LockSlot {
        override val name = "broken"
        override suspend fun read(): String? = throw IOException("нет доступа")
        override suspend fun write(marker: String) = throw IOException("нет доступа")
        override suspend fun clear() = throw IOException("нет доступа")
    }

    private val slots = listOf(MemorySlot("prefs"), MemorySlot("room"), MemorySlot("file"))
    private fun store() = ServiceLockStore(slots, currentVersionCode = 1) { 777L }
    private fun checker(store: ServiceLockStore, feed: VersionFeed) = UpdateChecker(feed, { true }, 1, store)

    private val apk = "https://khalen-k.com/kai/appk/K-Ai-APPK-v1.0.0.apk"

    @Test
    fun serverUnavailable_neverLocks() = runTest {
        val s = store()
        val c = checker(s) { throw IOException("timeout") }
        assertEquals(UpdateCheckResult.Failed, c.checkNow())
        assertNull(s.lock.value)
        assertTrue(slots.all { it.value == null })
        assertEquals(UpdateConfig.DEFAULT_DONATE_URL, c.donateUrl.value)
    }

    @Test
    fun brokenOrForeignFile_neverLocks() = runTest {
        val s = store()
        for (text in listOf("<html>502</html>", "{}", """{"serviceStatus":"maintenance"}""", """{"serviceStatus":""}""")) {
            checker(s) { text }.checkNow()
            assertNull(text, s.lock.value)
        }
    }

    @Test
    fun explicitStopped_locksInAllThreeSlots_andSurvivesRestart() = runTest {
        val s = store()
        checker(s) { """{"versionCode":1,"versionName":"1.0.0","apkUrl":"$apk","serviceStatus":"stopped"}""" }.checkNow()
        assertNotNull(s.lock.value)
        assertTrue(slots.all { it.value == "v1|STOPPED|1|777" })
        // «перезапуск»: новый объект, сервер недоступен — остановка остаётся
        val restarted = store()
        assertNotNull(restarted.refresh())
        checker(restarted) { throw IOException("offline") }.checkNow()
        assertNotNull(restarted.lock.value)
    }

    @Test
    fun stoppedIsCaseInsensitive_andWorksEvenWithBrokenUpdateOffer() = runTest {
        val s = store()
        checker(s) { """{"serviceStatus":" STOPPED "}""" }.checkNow()
        assertNotNull(s.lock.value)
    }

    @Test
    fun clearingOneSlot_doesNotUnlock_andSlotIsRestored() = runTest {
        val s = store()
        s.apply(ServiceManifest("stopped"))
        slots[0].value = null
        slots[2].value = null
        assertNotNull(store().refresh())
        assertTrue(slots.all { it.value == "v1|STOPPED|1|777" })
    }

    @Test
    fun damagedMarker_countsAsLock() = runTest {
        slots[1].value = "garbage"
        assertNotNull(store().refresh())
    }

    @Test
    fun onlyExplicitActive_unlocks() = runTest {
        val s = store()
        s.apply(ServiceManifest("stopped"))
        s.apply(ServiceManifest(null))
        assertNotNull(s.lock.value)
        checker(s) { """{"serviceStatus":"active"}""" }.checkNow()
        assertNull(s.lock.value)
        assertTrue(slots.all { it.value == null })
    }

    @Test
    fun brokenSlot_doesNotBreakLocking() = runTest {
        val mem = MemorySlot("room")
        val s = ServiceLockStore(listOf(BrokenSlot(), mem), 1) { 5L }
        s.apply(ServiceManifest("stopped"))
        assertNotNull(s.lock.value)
        assertEquals("v1|STOPPED|1|5", mem.value)
    }

    @Test
    fun rules() {
        assertTrue(ServiceLockRules.isStop(ServiceManifest("stopped")))
        assertFalse(ServiceLockRules.isStop(ServiceManifest(null)))
        assertFalse(ServiceLockRules.isStop(ServiceManifest("active")))
        assertTrue(ServiceLockRules.mayUnlock(ServiceManifest("active")))
        assertFalse(ServiceLockRules.mayUnlock(ServiceManifest(null)))
    }

    // ---------------------------------------------------------------- version.json и проверка APK
    @Test
    fun manifest_trustedApkLinkOnly() {
        assertTrue(UpdateManifestParser.isTrustedApkLink(apk))
        listOf(
            "http://khalen-k.com/kai/appk/a.apk",
            "https://evil.com/kai/appk/a.apk",
            "https://khalen-k.com/kai/a.apk",
            "https://khalen-k.com/kchat/a.apk",
            "https://khalen-k.com/kai/appk/../x.apk",
            "https://khalen-k.com/kai/appk/a.apk?x=1",
            "https://u@khalen-k.com/kai/appk/a.apk",
            "https://khalen-k.com:8443/kai/appk/a.apk",
            "https://khalen-k.com/kai/appk/a.zip",
        ).forEach { assertFalse(it, UpdateManifestParser.isTrustedApkLink(it)) }
    }

    @Test
    fun manifest_newerVersionIsOffered_withShaAndCert() = runTest {
        val sha = "a".repeat(64)
        val c = checker(store()) {
            """{"versionCode":2,"versionName":"1.0.1","apkUrl":"$apk","sha256":"$sha","certSha256":"${UpdateConfig.DEVELOPER_CERT_SHA256.uppercase()}"}"""
        }
        val r = c.checkNow()
        assertTrue(r is UpdateCheckResult.Available)
        assertEquals(sha, (r as UpdateCheckResult.Available).info.sha256)
    }

    @Test
    fun manifest_foreignCertificate_isRejected() {
        val text = """{"versionCode":2,"versionName":"1.0.1","apkUrl":"$apk","certSha256":"${"b".repeat(64)}"}"""
        assertNull(UpdateManifestParser.parse(text))
        assertNull(UpdateManifestParser.parse("""{"versionCode":2,"versionName":"1.0.1","apkUrl":"$apk","sha256":"xyz"}"""))
    }

    @Test
    fun apkIntegrity() {
        val bytes = "apk".toByteArray()
        val hex = ApkIntegrity.sha256Hex(bytes)
        assertEquals(ApkIntegrity.Verdict.MATCH, ApkIntegrity.verdict(hex, hex.uppercase()))
        assertEquals(ApkIntegrity.Verdict.MISMATCH, ApkIntegrity.verdict(hex, "0".repeat(64)))
        assertEquals(ApkIntegrity.Verdict.NOT_PROVIDED, ApkIntegrity.verdict(hex, null))
        assertTrue(ApkIntegrity.signedByDeveloper(setOf(UpdateConfig.DEVELOPER_CERT_SHA256)))
        assertFalse(ApkIntegrity.signedByDeveloper(setOf(UpdateConfig.DEVELOPER_CERT_SHA256, "c".repeat(64))))
        assertFalse(ApkIntegrity.signedByDeveloper(emptySet()))
    }
}
