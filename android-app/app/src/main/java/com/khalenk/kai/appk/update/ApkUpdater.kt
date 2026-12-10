package com.khalenk.kai.appk.update

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.core.content.FileProvider
import com.khalenk.kai.appk.BuildConfig
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import javax.net.ssl.HttpsURLConnection
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

enum class UpdateFailure { NETWORK, UNTRUSTED_LINK, TOO_LARGE, INTEGRITY, NOT_KAI, WRONG_CERT, STORAGE }

class UpdateFailedException(val failure: UpdateFailure, message: String, cause: Throwable? = null) : IOException(message, cause)

sealed interface UpdateDownloadState {
    data object Idle : UpdateDownloadState
    data class Downloading(val versionCode: Int, val percent: Int?) : UpdateDownloadState
    data class Ready(val versionCode: Int, val file: File) : UpdateDownloadState
    data class Failed(val versionCode: Int, val failure: UpdateFailure) : UpdateDownloadState
}

/**
 * «Обновить сейчас»: APK скачивается только с https://khalen-k.com/kai/appk/ (без переходов на другие
 * адреса), проверяется SHA-256 из version.json, имя пакета com.khalenk.kai.appk, номер версии и
 * отпечаток сертификата CN=Khalen K; только после этого открывается системный установщик Android.
 */
class ApkUpdater(private val context: Context, private val scope: CoroutineScope) {
    private val dir = File(context.cacheDir, "updates")
    private val target = File(dir, "kai-appk-update.apk")
    private val part = File(dir, "kai-appk-update.apk.part")
    private var job: Job? = null

    private val _state = MutableStateFlow<UpdateDownloadState>(UpdateDownloadState.Idle)
    val state: StateFlow<UpdateDownloadState> = _state.asStateFlow()

    @Synchronized
    fun start(info: UpdateInfo) {
        val current = _state.value
        if (current is UpdateDownloadState.Downloading && current.versionCode == info.versionCode) return
        job?.cancel()
        _state.value = UpdateDownloadState.Downloading(info.versionCode, 0)
        job = scope.launch {
            _state.value = try {
                withContext(Dispatchers.IO) {
                    download(info)
                    checkPackage(target, info)
                }
                UpdateDownloadState.Ready(info.versionCode, target)
            } catch (e: UpdateFailedException) {
                Log.w(TAG, "Обновление ${info.versionName} остановлено: ${e.failure}")
                clear()
                UpdateDownloadState.Failed(info.versionCode, e.failure)
            }
        }
    }

    fun installIntent(file: File): Intent {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.updates", file)
        return Intent(Intent.ACTION_VIEW)
            .setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    }

    fun clear() {
        part.delete()
        target.delete()
    }

    private fun download(info: UpdateInfo) {
        if (!UpdateManifestParser.isTrustedApkLink(info.apkUrl)) throw UpdateFailedException(UpdateFailure.UNTRUSTED_LINK, "untrusted")
        if (!dir.isDirectory && !dir.mkdirs()) throw UpdateFailedException(UpdateFailure.STORAGE, "no dir")
        clear()
        val connection = (URL(info.apkUrl).openConnection() as? HttpsURLConnection)
            ?: throw UpdateFailedException(UpdateFailure.UNTRUSTED_LINK, "not https")
        try {
            connection.instanceFollowRedirects = false
            connection.connectTimeout = 10_000
            connection.readTimeout = 20_000
            connection.useCaches = false
            connection.setRequestProperty("User-Agent", "K-Ai-APPK")
            connection.setRequestProperty("Accept-Encoding", "identity")
            if (connection.responseCode != HttpURLConnection.HTTP_OK) throw IOException("HTTP ${connection.responseCode}")
            val length = connection.contentLengthLong
            if (length > MAX_BYTES) throw UpdateFailedException(UpdateFailure.TOO_LARGE, "too large")
            var read = 0L
            connection.inputStream.use { input ->
                part.outputStream().use { out ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        val n = input.read(buffer)
                        if (n < 0) break
                        read += n
                        if (read > MAX_BYTES) throw UpdateFailedException(UpdateFailure.TOO_LARGE, "too large")
                        out.write(buffer, 0, n)
                        _state.value = UpdateDownloadState.Downloading(
                            info.versionCode,
                            if (length > 0) (read * 100 / length).toInt().coerceIn(0, 100) else null,
                        )
                    }
                }
            }
            if (length > 0 && read != length) throw IOException("truncated")
            if (ApkIntegrity.verdict(ApkIntegrity.sha256Hex(part), info.sha256) == ApkIntegrity.Verdict.MISMATCH) {
                throw UpdateFailedException(UpdateFailure.INTEGRITY, "sha256 mismatch")
            }
            if (!part.renameTo(target)) throw UpdateFailedException(UpdateFailure.STORAGE, "rename")
        } catch (e: UpdateFailedException) {
            throw e
        } catch (e: IOException) {
            throw UpdateFailedException(UpdateFailure.NETWORK, e.javaClass.simpleName, e)
        } finally {
            connection.disconnect()
        }
    }

    /** Архив — это K-Ai APPK, новее текущей сборки и подписан сертификатом CN=Khalen K. */
    private fun checkPackage(file: File, info: UpdateInfo) {
        val archive = archiveInfo(file) ?: throw UpdateFailedException(UpdateFailure.NOT_KAI, "not a package")
        @Suppress("DEPRECATION")
        val code = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) archive.longVersionCode else archive.versionCode.toLong()
        if (archive.packageName != context.packageName || code <= BuildConfig.VERSION_CODE || code != info.versionCode.toLong()) {
            throw UpdateFailedException(UpdateFailure.NOT_KAI, "package")
        }
        if (!ApkIntegrity.signedByDeveloper(certificates(archive))) {
            throw UpdateFailedException(UpdateFailure.WRONG_CERT, "certificate")
        }
    }

    @Suppress("DEPRECATION")
    private fun archiveInfo(file: File): PackageInfo? {
        val pm = context.packageManager
        val flag = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) PackageManager.GET_SIGNING_CERTIFICATES else PackageManager.GET_SIGNATURES
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.getPackageArchiveInfo(file.path, PackageManager.PackageInfoFlags.of(flag.toLong()))
        } else {
            pm.getPackageArchiveInfo(file.path, flag)
        }
    }

    @SuppressLint("PackageManagerGetSignatures")
    @Suppress("DEPRECATION")
    private fun certificates(info: PackageInfo): Set<String> {
        val signatures = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            info.signingInfo?.let { if (it.hasMultipleSigners()) it.apkContentsSigners else it.signingCertificateHistory }
        } else {
            info.signatures
        } ?: return emptySet()
        return signatures.map { ApkIntegrity.sha256Hex(it.toByteArray()) }.toSet()
    }

    private companion object {
        const val TAG = "ApkUpdater"
        const val MAX_BYTES = 128L * 1024 * 1024
    }
}
