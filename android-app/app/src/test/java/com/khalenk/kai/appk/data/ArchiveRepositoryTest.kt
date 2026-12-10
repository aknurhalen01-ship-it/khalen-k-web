package com.khalenk.kai.appk.data

import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner

/** Архив «Мои разборы» в Room: сохранение, ротация после 50, удаление, очистка. */
@RunWith(RobolectricTestRunner::class)
class ArchiveRepositoryTest {

    private lateinit var db: KaiDatabase
    private lateinit var repo: ArchiveRepository
    private var clock = 1_000L

    @Before
    fun setUp() {
        db = Room.inMemoryDatabaseBuilder(ApplicationProvider.getApplicationContext(), KaiDatabase::class.java)
            .addCallback(KaiDatabase.SECURE_DELETE)
            .allowMainThreadQueries()
            .build()
        repo = ArchiveRepository(db) { clock++ }
    }

    @After
    fun tearDown() {
        db.close()
    }

    private fun entity(n: Int) = AnalysisEntity(
        createdAt = 0,
        authority = "акимат района",
        target = "complaint",
        lang = "ru",
        model = "gemini-3.5-flash-lite",
        applicationClean = "Заявление $n",
        responseClean = "Ответ $n",
        resultText = "Разбор $n",
        resultMarkdown = "# Разбор $n",
        draft = "Проект $n",
    )

    @Test
    fun save_andRead() = runTest {
        val id = repo.save(entity(1))
        val saved = repo.get(id)!!
        assertEquals("Заявление 1", saved.applicationClean)
        assertEquals("Разбор 1", saved.resultText)
        assertTrue(saved.createdAt > 0)
        assertEquals(1, repo.all.first().size)
    }

    @Test
    fun rotation_keepsOnly50Newest() = runTest {
        repeat(55) { repo.save(entity(it + 1)) }
        assertEquals(KaiDatabase.MAX_RECORDS, repo.count())
        val all = repo.all.first()
        assertEquals("Заявление 55", all.first().applicationClean)
        assertEquals("Заявление 6", all.last().applicationClean)
        assertFalse(all.any { it.applicationClean == "Заявление 5" })
    }

    @Test
    fun delete_oneRecord() = runTest {
        val a = repo.save(entity(1))
        val b = repo.save(entity(2))
        assertTrue(repo.delete(a))
        assertFalse(repo.delete(a))
        assertNull(repo.get(a))
        assertEquals(listOf(b), repo.all.first().map { it.id })
    }

    @Test
    fun clearAll_removesEverything() = runTest {
        repeat(3) { repo.save(entity(it)) }
        assertEquals(3, repo.clearAll())
        assertEquals(0, repo.count())
        assertTrue(repo.all.first().isEmpty())
    }

    @Test
    fun lockTable_readWriteClear() = runTest {
        assertNull(db.lock().read())
        db.lock().write("v1|STOPPED|1|5")
        assertEquals("v1|STOPPED|1|5", db.lock().read())
        db.lock().clear()
        assertNull(db.lock().read())
    }
}
