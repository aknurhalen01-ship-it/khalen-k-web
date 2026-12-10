package com.khalenk.kai.appk.di

import android.content.Context
import com.khalenk.kai.appk.BuildConfig
import com.khalenk.kai.appk.ai.AnalysisEngine
import com.khalenk.kai.appk.ai.GeminiClient
import com.khalenk.kai.appk.auth.CredentialProvider
import com.khalenk.kai.appk.auth.CredentialSource
import com.khalenk.kai.appk.update.UpdateConfig
import com.khalenk.kai.appk.crash.CrashStore
import com.khalenk.kai.appk.auth.TokenStore
import com.khalenk.kai.appk.auth.UiPrefs
import com.khalenk.kai.appk.data.ArchiveRepository
import com.khalenk.kai.appk.data.KaiDatabase
import com.khalenk.kai.appk.pdf.PdfTextExtractor
import com.khalenk.kai.appk.update.ApkUpdater
import com.khalenk.kai.appk.update.FileLockSlot
import com.khalenk.kai.appk.update.HttpsVersionFeed
import com.khalenk.kai.appk.update.PrefsLockSlot
import com.khalenk.kai.appk.update.RoomLockSlot
import com.khalenk.kai.appk.update.ServiceLockStore
import com.khalenk.kai.appk.update.UpdateChecker
import com.khalenk.kai.appk.update.hasInternet
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import java.io.File
import javax.inject.Singleton
import com.khalenk.kai.appk.ui.analyzer.AnalysisRunner
import com.khalenk.kai.appk.ui.analyzer.AnalyzerEnvironment
import com.khalenk.kai.appk.ui.analyzer.ArchiveSaver
import com.khalenk.kai.appk.ui.analyzer.PdfSource
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn

@Module
@InstallIn(SingletonComponent::class)
object AppModule {

    @Provides @Singleton
    fun appScope(): CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    @Provides @Singleton
    fun tokenStore(@ApplicationContext context: Context): TokenStore =
        TokenStore(TokenStore.encryptedPrefs(context))

    @Provides @Singleton
    fun crashStore(@ApplicationContext context: Context): CrashStore =
        CrashStore(File(context.noBackupFilesDir, CrashStore.FILE_NAME))

    @Provides @Singleton
    fun uiPrefs(@ApplicationContext context: Context): UiPrefs =
        UiPrefs(context.getSharedPreferences(UiPrefs.FILE, Context.MODE_PRIVATE))

    /** Личный ключ → "publicApiKey" из version.json → резервный ключ сборки (local.properties, не в git). */
    @Provides @Singleton
    fun credentialProvider(store: TokenStore, ui: UiPrefs): CredentialProvider {
        store.purgeLegacyOAuth()
        ui.purgeLegacy()
        return CredentialProvider(
            personalKey = store::apiKey,
            remoteKey = { ui.publicKey },
            fallbackKey = BuildConfig.PUBLIC_API_KEY_FALLBACK,
        )
    }

    @Provides
    fun credentialSource(provider: CredentialProvider): CredentialSource = provider

    @Provides @Singleton
    fun database(@ApplicationContext context: Context): KaiDatabase = KaiDatabase.create(context)

    @Provides @Singleton
    fun archive(db: KaiDatabase): ArchiveRepository = ArchiveRepository(db)

    @Provides @Singleton
    fun geminiClient(): GeminiClient = GeminiClient(
        appHeaders = mapOf(
            "X-Android-Package" to BuildConfig.APPLICATION_ID,
            "X-Android-Cert" to UpdateConfig.DEVELOPER_CERT_SHA1,
        ),
    )

    @Provides @Singleton
    fun engine(client: GeminiClient): AnalysisEngine = AnalysisEngine(client)

    @Provides @Singleton
    fun pdf(@ApplicationContext context: Context): PdfTextExtractor = PdfTextExtractor(context)

    @Provides @Singleton
    fun lockStore(@ApplicationContext context: Context, db: KaiDatabase): ServiceLockStore = ServiceLockStore(
        slots = listOf(
            PrefsLockSlot(TokenStore.encryptedPrefs(context, "kai_service")),
            RoomLockSlot(db.lock()),
            FileLockSlot(File(context.noBackupFilesDir, "service.lock")),
        ),
        currentVersionCode = BuildConfig.VERSION_CODE,
    )

    @Provides @Singleton
    fun updateChecker(@ApplicationContext context: Context, lockStore: ServiceLockStore, ui: UiPrefs): UpdateChecker = UpdateChecker(
        feed = HttpsVersionFeed(),
        isOnline = { context.hasInternet() },
        currentVersionCode = BuildConfig.VERSION_CODE,
        lockStore = lockStore,
        onPublicKey = { ui.publicKey = it },
        initialSmasDisabled = ui.smasDisabled,
        onSmasDisabled = { ui.smasDisabled = it },
    )

    @Provides @Singleton
    fun apkUpdater(@ApplicationContext context: Context, scope: CoroutineScope): ApkUpdater = ApkUpdater(context, scope)

    // ---------------------------------------------------------------- зависимости экрана анализа
    @Provides
    fun analysisRunner(engine: AnalysisEngine): AnalysisRunner = AnalysisRunner(engine::run)

    @Provides
    fun archiveSaver(repo: ArchiveRepository): ArchiveSaver = ArchiveSaver { repo.save(it) }

    @Provides
    fun pdfSource(extractor: PdfTextExtractor): PdfSource = PdfSource(extractor::extract)

    @Provides @Singleton
    fun analyzerEnvironment(
        ui: UiPrefs,
        lockStore: ServiceLockStore,
        updates: UpdateChecker,
        scope: CoroutineScope,
    ): AnalyzerEnvironment =
        object : AnalyzerEnvironment {
            override val lang: String get() = ui.lang
            override val locked: StateFlow<Boolean> =
                lockStore.lock.map { it != null }.stateIn(scope, SharingStarted.Eagerly, lockStore.lock.value != null)
            override val cleanDispatcher: CoroutineDispatcher = Dispatchers.Default
            override val smasDisabled: StateFlow<Boolean> = updates.smasDisabled
        }
}
