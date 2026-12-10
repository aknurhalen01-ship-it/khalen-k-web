package com.khalenk.kai.appk

import android.content.ClipboardManager
import android.content.Context
import android.content.res.Configuration
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.lifecycle.lifecycleScope
import com.khalenk.kai.appk.auth.UiPrefs
import com.khalenk.kai.appk.ui.KaiRoot
import com.khalenk.kai.appk.ui.MainViewModel
import com.khalenk.kai.appk.ui.components.SafeClipboardManager
import com.khalenk.kai.appk.ui.components.readClipboardText
import com.khalenk.kai.appk.ui.theme.Kai
import com.khalenk.kai.appk.ui.theme.KaiTheme
import dagger.hilt.android.AndroidEntryPoint
import java.util.Locale
import kotlinx.coroutines.flow.distinctUntilChangedBy
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch

@AndroidEntryPoint
class MainActivity : ComponentActivity() {

    private val main: MainViewModel by viewModels()
    private val safeClipboard by lazy { SafeClipboardManager(this) }

    /** Язык интерфейса ҚАЗ / РУС / ENG выбирается в приложении и применяется к контексту активности. */
    override fun attachBaseContext(newBase: Context) {
        val lang = UiPrefs(newBase.getSharedPreferences(UiPrefs.FILE, Context.MODE_PRIVATE)).lang
        val locale = Locale(lang)
        Locale.setDefault(locale)
        val config = Configuration(newBase.resources.configuration)
        config.setLocale(locale)
        // Принудительно тёмный режим для всего, что Android рисует сам (системные окна, ресурсы -night):
        // приложение не смешивает светлые системные цвета со своим светлым текстом.
        config.uiMode = (config.uiMode and Configuration.UI_MODE_NIGHT_MASK.inv()) or Configuration.UI_MODE_NIGHT_YES
        super.attachBaseContext(newBase.createConfigurationContext(config))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Тёмные системные панели со светлыми значками при любой системной теме (без аргументов Android
        // на светлой теме телефона рисовал тёмные значки строки состояния на тёмном фоне приложения).
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Kai.Bg.toArgb()),
            navigationBarStyle = SystemBarStyle.dark(Kai.Card.toArgb()),
        )
        setContent {
            KaiTheme {
                // Все поля ввода вставляют из буфера только простой текст через безопасное чтение.
                CompositionLocalProvider(LocalClipboardManager provides safeClipboard) {
                    KaiRoot(main, onInstall = { file -> startActivity(main.installIntent(file)) })
                }
            }
        }
        lifecycleScope.launch {
            main.session.distinctUntilChangedBy { it.lang }.drop(1).collect { recreate() }
        }
    }

    override fun onStart() {
        super.onStart()
        main.onStart()
    }

    /**
     * Возврат из Custom Tab aistudio.google.com/apikey: буфер обмена доступен приложению только с фокусом
     * окна (Android 10+), поэтому ключ читается здесь. После сохранения буфер очищается.
     */
    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus || !main.awaitingClipboard) return
        val cm = getSystemService(ClipboardManager::class.java)
        // До v1.0.3 здесь был прямой вызов primaryClip/coerceToText без защиты — один из источников вылета.
        val text = readClipboardText(cm, this)
        if (main.onClipboard(text)) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                try {
                    cm?.clearPrimaryClip()
                } catch (e: RuntimeException) {
                    Log.w("MainActivity", "Не удалось очистить буфер: ${e.javaClass.simpleName}")
                }
            }
            Toast.makeText(this, R.string.key_saved, Toast.LENGTH_LONG).show()
        }
    }
}
