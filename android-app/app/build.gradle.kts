import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.ksp)
    alias(libs.plugins.hilt)
}

/**
 * Подпись релиза берётся из keystore.properties (файл и ключ не попадают в git).
 * Тот же сертификат разработчика CN=Khalen K, что и у K-Chat, но другой applicationId —
 * поэтому Android обновляет K-Ai APPK и K-Chat полностью независимо.
 */
val keystoreProperties = Properties().apply {
    val file = rootProject.file("keystore.properties")
    if (file.exists()) file.inputStream().use(::load)
}

/**
 * Резервный общий ключ Google AI Studio (Free Tier) — из local.properties (kai.publicApiKey=…), файл в .gitignore,
 * поэтому значение не попадает в git. В приложении он нужен, только пока khalen-k.com/kai/appk/version.json
 * ни разу не ответил: основной источник общего ключа — поле "publicApiKey" на сервере.
 */
val localProperties = Properties().apply {
    val file = rootProject.file("local.properties")
    if (file.exists()) file.inputStream().use(::load)
}
val publicApiKeyFallback: String = localProperties.getProperty("kai.publicApiKey").orEmpty().trim()
    .filter { it.isLetterOrDigit() || it in "._-" }

val appVersionName = "1.0.9"
val releaseApkName = "K-Ai-APPK-v$appVersionName.apk"

android {
    namespace = "com.khalenk.kai.appk"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.khalenk.kai.appk"
        minSdk = 26
        targetSdk = 35
        versionCode = 10
        versionName = appVersionName
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("String", "PUBLIC_API_KEY_FALLBACK", "\"$publicApiKeyFallback\"")
    }

    signingConfigs {
        if (keystoreProperties.containsKey("storeFile")) {
            create("release") {
                storeFile = rootProject.file(keystoreProperties.getProperty("storeFile"))
                storePassword = keystoreProperties.getProperty("storePassword")
                keyAlias = keystoreProperties.getProperty("keyAlias")
                keyPassword = keystoreProperties.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
            signingConfigs.findByName("release")?.let { signingConfig = it }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    testOptions {
        unitTests {
            isIncludeAndroidResources = true
            all { it.maxHeapSize = "2g" }
        }
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

// Имя релизного файла: K-Ai-APPK-v1.0.0.apk
android.applicationVariants.all {
    val variant = this
    outputs.all {
        if (variant.buildType.name == "release") {
            (this as com.android.build.gradle.internal.api.BaseVariantOutputImpl).outputFileName = releaseApkName
        }
    }
}

// Готовый подписанный APK копируется в корень проекта (C:\khalen-k-kai\appk\K-Ai-APPK-v1.0.0.apk)
// Обычное копирование одного файла: Copy в корень проекта пытался бы хешировать весь каталог (.gradle, build).
val copyReleaseApk by tasks.registering {
    val source = layout.buildDirectory.file("outputs/apk/release/$releaseApkName")
    val target = rootProject.layout.projectDirectory.file(releaseApkName)
    doNotTrackState("копируется один готовый файл в корень проекта")
    doLast {
        source.get().asFile.copyTo(target.asFile, overwrite = true)
    }
}
tasks.matching { it.name == "assembleRelease" }.configureEach { finalizedBy(copyReleaseApk) }

ksp {
    arg("room.schemaLocation", "$projectDir/schemas")
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.navigation.compose)

    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.graphics)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.material.icons.extended)
    debugImplementation(libs.androidx.compose.ui.tooling)
    debugImplementation(libs.androidx.compose.ui.test.manifest)

    implementation(libs.androidx.room.runtime)
    implementation(libs.androidx.room.ktx)
    ksp(libs.androidx.room.compiler)

    implementation(libs.hilt.android)
    ksp(libs.hilt.compiler)
    implementation(libs.androidx.hilt.navigation.compose)

    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.androidx.security.crypto)
    implementation(libs.androidx.browser)
    implementation(libs.okhttp)
    implementation(libs.pdfbox.android)

    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.robolectric)
    testImplementation(libs.androidx.test.core)
    testImplementation(libs.androidx.test.ext.junit)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(platform(libs.androidx.compose.bom))
    testImplementation(libs.androidx.compose.ui.test.junit4)
}
