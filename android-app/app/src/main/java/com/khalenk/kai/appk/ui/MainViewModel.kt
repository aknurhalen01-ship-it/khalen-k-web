package com.khalenk.kai.appk.ui

import android.content.Intent
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.khalenk.kai.appk.auth.ApiKeys
import com.khalenk.kai.appk.auth.CredentialProvider
import com.khalenk.kai.appk.auth.KeySource
import com.khalenk.kai.appk.auth.TokenStore
import com.khalenk.kai.appk.auth.UiPrefs
import com.khalenk.kai.appk.crash.CrashStore
import com.khalenk.kai.appk.update.ApkUpdater
import com.khalenk.kai.appk.update.ServiceLock
import com.khalenk.kai.appk.update.ServiceLockStore
import com.khalenk.kai.appk.update.UpdateCheckResult
import com.khalenk.kai.appk.update.UpdateChecker
import com.khalenk.kai.appk.update.UpdateDownloadState
import com.khalenk.kai.appk.update.UpdateInfo
import dagger.hilt.android.lifecycle.HiltViewModel
import javax.inject.Inject
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class SessionState(
    /** Откуда сейчас берётся доступ к Gemini: личный ключ, общий бесплатный или никакого. */
    val keySource: KeySource = KeySource.NONE,
    val termsAccepted: Boolean = false,
    val lang: String = "ru",
    /** Окно ключа Google AI Studio или null — окно закрыто. */
    val keyDialog: KeyDialog? = null,
    val updateCheck: UpdateCheckResult? = null,
)

/** Почему открыто окно ключа. */
enum class KeyReason { MANUAL, SHARED_LIMIT, KEY_REJECTED, NO_KEY }

data class KeyDialog(
    val reason: KeyReason,
    val details: List<String> = emptyList(),
    val awaitingClipboard: Boolean = false,
    val error: KeyError? = null,
)

enum class KeyError { NOT_FOUND, INVALID }

@HiltViewModel
class MainViewModel @Inject constructor(
    private val keys: CredentialProvider,
    private val store: TokenStore,
    private val ui: UiPrefs,
    private val lockStore: ServiceLockStore,
    private val updates: UpdateChecker,
    private val updater: ApkUpdater,
    private val crashes: CrashStore,
) : ViewModel() {

    /** Текст последнего сбоя (сохранён перехватчиком) — показывается один раз при следующем запуске. */
    private val _crash = MutableStateFlow(crashes.pending())
    val crash: StateFlow<String?> = _crash.asStateFlow()

    fun dismissCrash() {
        crashes.clear()
        _crash.value = null
    }

    private val _session = MutableStateFlow(snapshot())
    val session: StateFlow<SessionState> = _session.asStateFlow()

    val lock: StateFlow<ServiceLock?> = lockStore.lock
    val update: StateFlow<UpdateInfo?> = updates.available
    val download: StateFlow<UpdateDownloadState> = updater.state
    /** Ссылка «Поддержать проект»; null — поле donateUrl в version.json явно пустое, раздел скрыт. */
    val donateUrl: StateFlow<String?> = updates.donateUrl

    private fun snapshot(base: SessionState = SessionState()) = base.copy(
        keySource = keys.source(),
        termsAccepted = ui.termsAccepted,
        lang = ui.lang,
    )

    private fun refresh() = _session.update { snapshot(it) }

    /**
     * При каждом запуске: отметка остановки читается локально, затем (если есть сеть) фоном читается
     * version.json — версия, статус сервиса, ссылка поддержки и общий бесплатный ключ "publicApiKey".
     */
    fun onStart() {
        viewModelScope.launch {
            lockStore.refresh()
            val r = updates.checkOnStart()
            _session.update { snapshot(it).copy(updateCheck = r) }
        }
    }

    fun checkUpdatesNow() {
        viewModelScope.launch {
            _session.update { it.copy(updateCheck = null) }
            val r = updates.checkNow()
            _session.update { snapshot(it).copy(updateCheck = r) }
        }
    }

    fun startUpdate(info: UpdateInfo) = updater.start(info)
    fun installIntent(file: java.io.File): Intent = updater.installIntent(file)
    fun dismissUpdate() = updates.dismiss()

    fun acceptTerms() {
        ui.termsAccepted = true
        refresh()
    }

    fun setLang(lang: String) {
        ui.lang = lang
        refresh()
    }

    fun removeApiKey() {
        store.removeApiKey()
        refresh()
    }

    // ---------------------------------------------------------------- личный ключ Google AI Studio
    fun showKeyDialog(reason: KeyReason, details: List<String> = emptyList()) =
        _session.update { it.copy(keyDialog = KeyDialog(reason, details)) }

    fun closeKeyDialog() = _session.update { it.copy(keyDialog = null) }

    /** Пользователь ушёл в Custom Tab aistudio.google.com/apikey — при возврате читаем буфер обмена. */
    fun awaitKeyFromClipboard() = _session.update { s ->
        s.copy(keyDialog = (s.keyDialog ?: KeyDialog(KeyReason.MANUAL)).copy(awaitingClipboard = true, error = null))
    }

    val awaitingClipboard: Boolean get() = _session.value.keyDialog?.awaitingClipboard == true

    /** Текст буфера обмена после возврата в приложение. true — ключ найден и сохранён. */
    fun onClipboard(text: CharSequence?): Boolean {
        val key = ApiKeys.extract(text)
        if (key == null) {
            _session.update { s -> s.copy(keyDialog = s.keyDialog?.copy(awaitingClipboard = false, error = KeyError.NOT_FOUND)) }
            return false
        }
        return saveKey(key)
    }

    /** Ключ, вставленный вручную: мягкая проверка — trim, префикс AIza / AQ., длина 30–80. */
    fun saveKey(key: String): Boolean {
        if (!store.saveApiKey(key)) {
            _session.update { s -> s.copy(keyDialog = s.keyDialog?.copy(awaitingClipboard = false, error = KeyError.INVALID)) }
            return false
        }
        _session.update { snapshot(it).copy(keyDialog = null) }
        return true
    }
}
