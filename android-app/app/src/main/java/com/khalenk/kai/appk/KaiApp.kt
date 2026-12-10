package com.khalenk.kai.appk

import android.app.Application
import com.khalenk.kai.appk.crash.CrashReporter
import com.khalenk.kai.appk.crash.CrashStore
import dagger.hilt.android.HiltAndroidApp
import java.io.File

@HiltAndroidApp
class KaiApp : Application() {

    override fun onCreate() {
        // Перехватчик ставится первым: сбой даже при инициализации Hilt попадёт в журнал.
        CrashReporter.install(crashStore(this), "${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})")
        super.onCreate()
    }

    companion object {
        fun crashStore(app: Application): CrashStore = CrashStore(File(app.noBackupFilesDir, CrashStore.FILE_NAME))
    }
}
