package com.khalenk.kai.appk.data

import android.content.Context
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.Insert
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.Transaction
import androidx.sqlite.db.SupportSQLiteDatabase
import java.io.File
import kotlinx.coroutines.flow.Flow

/**
 * Запись архива «Мои разборы». Хранятся ТОЛЬКО очищенные тексты и итоговый разбор:
 * ни исходных PDF, ни сырых текстов, ни ФИО из поля «Ваше ФИО».
 */
@Entity(tableName = "analyses")
data class AnalysisEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val createdAt: Long,
    /** Госорган (уже обезличенный). */
    val authority: String,
    val target: String,
    val lang: String,
    val model: String,
    val applicationClean: String,
    val responseClean: String,
    /** Готовый разбор в виде текста (то, что копируется и экспортируется в .txt). */
    val resultText: String,
    /** Тот же разбор в Markdown (экспорт в .md). */
    val resultMarkdown: String,
    /** Проект документа отдельно — для «Скопировать готовый проект». */
    val draft: String,
)

/** Одно из трёх мест, где хранится отметка остановки сервиса (как в K-Chat). */
@Entity(tableName = "service_lock")
data class LockEntity(@PrimaryKey val id: Int = 1, val marker: String)

@Dao
interface AnalysisDao {
    @Insert
    suspend fun insert(entity: AnalysisEntity): Long

    @Query("DELETE FROM analyses WHERE id NOT IN (SELECT id FROM analyses ORDER BY createdAt DESC, id DESC LIMIT :keep)")
    suspend fun keepNewest(keep: Int)

    /** Сохранение с ротацией: остаются только [keep] последних записей. */
    @Transaction
    suspend fun insertRotating(entity: AnalysisEntity, keep: Int): Long {
        val id = insert(entity)
        keepNewest(keep)
        return id
    }

    @Query("SELECT * FROM analyses ORDER BY createdAt DESC, id DESC")
    fun observeAll(): Flow<List<AnalysisEntity>>

    @Query("SELECT * FROM analyses ORDER BY createdAt DESC, id DESC")
    suspend fun all(): List<AnalysisEntity>

    @Query("SELECT * FROM analyses WHERE id = :id")
    suspend fun get(id: Long): AnalysisEntity?

    @Query("DELETE FROM analyses WHERE id = :id")
    suspend fun delete(id: Long): Int

    @Query("DELETE FROM analyses")
    suspend fun deleteAll(): Int

    @Query("SELECT COUNT(*) FROM analyses")
    suspend fun count(): Int
}

@Dao
interface LockDao {
    @Query("SELECT marker FROM service_lock WHERE id = 1")
    suspend fun read(): String?

    @Query("INSERT OR REPLACE INTO service_lock (id, marker) VALUES (1, :marker)")
    suspend fun write(marker: String)

    @Query("DELETE FROM service_lock")
    suspend fun clear()
}

@Database(entities = [AnalysisEntity::class, LockEntity::class], version = 1, exportSchema = true)
abstract class KaiDatabase : RoomDatabase() {
    abstract fun analyses(): AnalysisDao
    abstract fun lock(): LockDao

    companion object {
        const val MAX_RECORDS = 50

        /** Включает безопасное удаление: удалённые записи затираются нулями на диске. */
        val SECURE_DELETE = object : Callback() {
            override fun onOpen(db: SupportSQLiteDatabase) {
                db.query("PRAGMA secure_delete = ON").close()
            }
        }

        /**
         * Файл базы — в noBackupFilesDir: закрытый каталог приложения, не попадает в резервные копии
         * Google и не переносится на другие устройства (вдобавок к allowBackup=false в манифесте).
         */
        fun create(context: Context): KaiDatabase = Room.databaseBuilder(
            context,
            KaiDatabase::class.java,
            File(context.noBackupFilesDir, "kai-appk.db").path,
        ).addCallback(SECURE_DELETE).build()
    }
}
