package com.khalenk.kai.appk.update

import android.content.SharedPreferences
import android.util.Log
import com.khalenk.kai.appk.data.LockDao
import java.io.File
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/** Отметка «Работа этой версии K-Ai APPK остановлена»: `v1|STOPPED|<versionCode>|<lockedAt>`. */
data class ServiceLock(val lockedVersionCode: Int, val lockedAt: Long) {
    fun encode(): String = "$FORMAT|STOPPED|$lockedVersionCode|$lockedAt"

    companion object {
        private const val FORMAT = "v1"

        /** null — пустая отметка; повреждённая отметка считается остановкой (как в K-Chat). */
        fun decode(text: String?, currentVersionCode: Int): ServiceLock? {
            if (text.isNullOrBlank()) return null
            val p = text.trim().split('|')
            val code = p.getOrNull(2)?.toIntOrNull()
            val at = p.getOrNull(3)?.toLongOrNull()
            if (p.size != 4 || p[0] != FORMAT || p[1] != "STOPPED" || code == null || at == null) {
                return ServiceLock(currentVersionCode, 0L)
            }
            return ServiceLock(code, at)
        }
    }
}

/** Правила остановки — без Android, чтобы их было легко читать и тестировать. */
object ServiceLockRules {
    const val STATUS_ACTIVE = "active"
    const val STATUS_STOPPED = "stopped"

    /** Остановка — ТОЛЬКО по явному `"serviceStatus": "stopped"` с khalen-k.com. */
    fun isStop(manifest: ServiceManifest): Boolean = manifest.serviceStatus == STATUS_STOPPED

    /** Снять остановку может только сам khalen-k.com, ответив `"active"`. */
    fun mayUnlock(manifest: ServiceManifest): Boolean = manifest.serviceStatus == STATUS_ACTIVE

    fun merge(found: List<ServiceLock>): ServiceLock? {
        if (found.isEmpty()) return null
        return ServiceLock(found.maxOf { it.lockedVersionCode }, found.minOf { it.lockedAt })
    }
}

/** Одно из трёх независимых мест хранения отметки. */
interface LockSlot {
    val name: String
    suspend fun read(): String?
    suspend fun write(marker: String)
    suspend fun clear()
}

class PrefsLockSlot(private val prefs: SharedPreferences) : LockSlot {
    override val name = "encrypted-prefs"
    override suspend fun read(): String? = prefs.getString(KEY, null)
    override suspend fun write(marker: String) { prefs.edit().putString(KEY, marker).commit() }
    override suspend fun clear() { prefs.edit().remove(KEY).commit() }
    private companion object { const val KEY = "service_lock" }
}

class RoomLockSlot(private val dao: LockDao) : LockSlot {
    override val name = "room"
    override suspend fun read(): String? = dao.read()
    override suspend fun write(marker: String) = dao.write(marker)
    override suspend fun clear() = dao.clear()
}

class FileLockSlot(private val file: File) : LockSlot {
    override val name = "file"
    override suspend fun read(): String? = withContext(Dispatchers.IO) { if (file.isFile) file.readText() else null }
    override suspend fun write(marker: String) = withContext(Dispatchers.IO) {
        file.parentFile?.mkdirs()
        val tmp = File(file.path + ".tmp")
        tmp.writeText(marker)
        if (!tmp.renameTo(file)) throw IOException("Не удалось записать отметку остановки")
    }
    override suspend fun clear() {
        withContext(Dispatchers.IO) { file.delete() }
    }
}

/**
 * Переключатель остановки. Вердикт приходит только из version.json с https://khalen-k.com.
 * Увиденная остановка пишется сразу в три места (EncryptedSharedPreferences, Room, файл в
 * noBackupFilesDir) и читается по ИЛИ: очистка части данных, перевод часов или отсутствие сети её
 * не снимают. Снимается только ответом khalen-k.com `"serviceStatus": "active"`.
 *
 * Недоступность сервера (нет сети, таймаут, сон, ошибка HTTP, битый файл) НИКОГДА не блокирует приложение.
 */
class ServiceLockStore(
    private val slots: List<LockSlot>,
    private val currentVersionCode: Int,
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val mutex = Mutex()
    private val _lock = MutableStateFlow<ServiceLock?>(null)
    val lock: StateFlow<ServiceLock?> = _lock.asStateFlow()

    suspend fun refresh(): ServiceLock? = mutex.withLock { readAll() }

    suspend fun apply(manifest: ServiceManifest): ServiceLock? = mutex.withLock {
        val current = readAll()
        when {
            ServiceLockRules.isStop(manifest) -> {
                val lock = ServiceLock(maxOf(currentVersionCode, current?.lockedVersionCode ?: 0), current?.lockedAt ?: now())
                slots.forEach { slot -> guarded(slot) { slot.write(lock.encode()) } }
                _lock.value = lock
                lock
            }
            current != null && ServiceLockRules.mayUnlock(manifest) -> {
                Log.i(TAG, "khalen-k.com ответил active: остановка снята")
                slots.forEach { slot -> guarded(slot) { slot.clear() } }
                _lock.value = null
                null
            }
            else -> current
        }
    }

    private suspend fun readAll(): ServiceLock? {
        val found = slots.map { slot -> slot to guardedRead(slot) }
        val decoded = found.mapNotNull { (_, text) -> ServiceLock.decode(text, currentVersionCode) }
        val merged = ServiceLockRules.merge(decoded)
        if (merged != null) {
            val encoded = merged.encode()
            found.filter { it.second != encoded }.forEach { (slot, _) -> guarded(slot) { slot.write(encoded) } }
        }
        _lock.value = merged
        return merged
    }

    private suspend fun guardedRead(slot: LockSlot): String? = try {
        slot.read()
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Log.w(TAG, "Отметка в ${slot.name} не читается", e)
        null
    }

    private suspend fun guarded(slot: LockSlot, action: suspend () -> Unit) {
        try {
            action()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(TAG, "Отметка в ${slot.name} не обновлена", e)
        }
    }

    private companion object {
        const val TAG = "ServiceLock"
    }
}
