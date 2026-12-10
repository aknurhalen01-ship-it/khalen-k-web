package com.khalenk.kai.appk.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.withContext

/** «Мои разборы»: не более 50 последних записей, всё локально. */
class ArchiveRepository(private val db: KaiDatabase, private val now: () -> Long = System::currentTimeMillis) {

    val all: Flow<List<AnalysisEntity>> = db.analyses().observeAll()

    suspend fun save(entity: AnalysisEntity): Long =
        db.analyses().insertRotating(entity.copy(id = 0, createdAt = now()), KaiDatabase.MAX_RECORDS)

    suspend fun get(id: Long): AnalysisEntity? = db.analyses().get(id)

    suspend fun delete(id: Long): Boolean = db.analyses().delete(id) > 0

    /** «Очистить весь архив безвозвратно»: удаление + VACUUM (с secure_delete страницы затираются). */
    suspend fun clearAll(): Int {
        val n = db.analyses().deleteAll()
        withContext(Dispatchers.IO) { db.openHelper.writableDatabase.execSQL("VACUUM") }
        return n
    }

    suspend fun count(): Int = db.analyses().count()
}
