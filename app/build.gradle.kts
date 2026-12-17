plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.ksp)
    alias(libs.plugins.hilt.android)
}

import java.io.FileInputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.Properties
import java.util.TimeZone
import org.gradle.api.GradleException

val versionProps = Properties().apply {
    val propsFile = rootProject.file("version.properties")
    if (propsFile.exists()) {
        FileInputStream(propsFile).use { load(it) }
    }
}
val defaultVersionCode = versionProps.getProperty("VERSION_CODE")?.trim()?.toIntOrNull()
    ?: error("Missing or invalid VERSION_CODE in version.properties")
val majorVersion = versionProps.getProperty("MAJOR")?.trim()?.toIntOrNull() ?: 0
val minorVersion = versionProps.getProperty("MINOR")?.trim()?.toIntOrNull() ?: 1
val patchVersion = versionProps.getProperty("PATCH")?.trim()?.toIntOrNull() ?: 0
val preRelease = versionProps.getProperty("PRE_RELEASE")?.trim().orEmpty()
val computedVersionName = if (preRelease.isNotEmpty()) {
    "$majorVersion.$minorVersion.$patchVersion-$preRelease"
} else {
    "$majorVersion.$minorVersion.$patchVersion"
}
val defaultVersionName = versionProps.getProperty("VERSION_NAME")?.trim()?.takeIf { it.isNotEmpty() }
    ?: computedVersionName

val buildTimestamp = SimpleDateFormat("yyyy.MM.dd.HHmm", Locale.US).format(Date())
val buildCreatedAt = project.findProperty("buildCreatedAt")?.toString()?.trim()?.takeIf { it.isNotEmpty() }
    ?: SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US).apply {
        timeZone = TimeZone.getTimeZone("UTC")
    }.format(Date())
val escapedBuildCreatedAt = buildCreatedAt.replace("\\", "\\\\").replace("\"", "\\\"")
val enableAbiSplits = project.findProperty("enableAbiSplits")?.toString()?.toBoolean() == true
val versionCodeOverride = project.findProperty("versionCodeOverride")?.toString()?.trim()?.toIntOrNull()
val versionNameOverride = project.findProperty("versionNameOverride")?.toString()?.takeIf { it.isNotBlank() }

fun resolveSingleVar(key: String, defaultValue: String): String =
    (System.getenv(key)?.takeIf { it.isNotBlank() }
        ?: project.findProperty(key)?.toString()?.takeIf { it.isNotBlank() }
        ?: defaultValue).trim()

fun escapeBuildConfig(value: String): String =
    value.replace("\\", "\\\\").replace("\"", "\\\"")

val feedbackEmail = resolveSingleVar("FEEDBACK_EMAIL", "fossrevive@proton.me")
val rawBetaStamp = project.findProperty("betaStamp")?.toString()?.trim()?.takeIf { it.isNotEmpty() }
val betaStamp = rawBetaStamp?.also { stamp ->
    require(stamp.matches(Regex("^d\\d{8}_\\d{4}$"))) {
        "betaStamp must match dYYYYMMDD_HHMM (got '$stamp')"
    }
}
val betaAppLabel = betaStamp?.let { stamp ->
    "Madhu ${stamp.substring(5, 9)}-${stamp.substring(10, 14)}"
}

val releaseKeystorePath = System.getenv("ANDROID_KEYSTORE_PATH")?.takeIf { it.isNotBlank() }
val releaseKeystorePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")
val releaseKeyAlias = System.getenv("ANDROID_KEY_ALIAS")?.takeIf { it.isNotBlank() }
val releaseKeyPassword = System.getenv("ANDROID_KEY_PASSWORD")
val hasReleaseSigning = releaseKeystorePath != null &&
    file(releaseKeystorePath).exists() &&
    !releaseKeystorePassword.isNullOrEmpty() &&
    releaseKeyAlias != null &&
    !releaseKeyPassword.isNullOrEmpty()

val requireBetaSigning = System.getenv("REQUIRE_BETA_SIGNING")?.trim().equals("true", ignoreCase = true) ||
    project.findProperty("REQUIRE_BETA_SIGNING")?.toString()?.trim().equals("true", ignoreCase = true)
val rawBetaKeystorePath = System.getenv("BETA_KEYSTORE_PATH")
val betaKeystorePath = rawBetaKeystorePath?.trim()?.takeIf { it.isNotEmpty() }
val betaKeystorePassword = System.getenv("BETA_KEYSTORE_PASSWORD")
val betaKeyAlias = System.getenv("BETA_KEY_ALIAS")?.trim()?.takeIf { it.isNotEmpty() }
val betaKeyPassword = System.getenv("BETA_KEY_PASSWORD")

if (requireBetaSigning || rawBetaKeystorePath != null) {
    if (betaKeystorePath == null || !file(betaKeystorePath).isFile) {
        throw GradleException(
            "Beta signing configuration invalid: BETA_KEYSTORE_PATH is missing or keystore file does not exist."
        )
    }
    if (betaKeystorePassword.isNullOrBlank()) {
        throw GradleException("Beta signing configuration invalid: BETA_KEYSTORE_PASSWORD is blank.")
    }
    if (betaKeyAlias.isNullOrBlank()) {
        throw GradleException("Beta signing configuration invalid: BETA_KEY_ALIAS is blank.")
    }
    if (betaKeyPassword.isNullOrBlank()) {
        throw GradleException("Beta signing configuration invalid: BETA_KEY_PASSWORD is blank.")
    }
}

val hasBetaSigning = betaKeystorePath != null &&
    file(betaKeystorePath).isFile &&
    !betaKeystorePassword.isNullOrBlank() &&
    !betaKeyAlias.isNullOrBlank() &&
    !betaKeyPassword.isNullOrBlank()

android {
    namespace = "com.madhumangal"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.fossrevive.madhumangal"
        minSdk = 26
        targetSdk = 36
        versionCode = versionCodeOverride ?: defaultVersionCode
        versionName = versionNameOverride ?: defaultVersionName
        manifestPlaceholders["appLabel"] = "@string/app_name"
        manifestPlaceholders["buildCreatedAt"] = buildCreatedAt
        buildConfigField("String", "BUILD_CREATED_AT", "\"$escapedBuildCreatedAt\"")
        buildConfigField("String", "FEEDBACK_EMAIL", "\"${escapeBuildConfig(feedbackEmail)}\"")
        resValue("string", "feedback_email", feedbackEmail)

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        vectorDrawables {
            useSupportLibrary = true
        }
    }

    signingConfigs {
        if (hasReleaseSigning) {
            create("release") {
                storeFile = file(releaseKeystorePath!!)
                storePassword = releaseKeystorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
        if (hasBetaSigning) {
            create("beta") {
                storeFile = file(betaKeystorePath!!)
                storePassword = betaKeystorePassword
                keyAlias = betaKeyAlias
                keyPassword = betaKeyPassword
            }
        }
    }

    flavorDimensions += "channel"
    productFlavors {
        create("dev") {
            dimension = "channel"
            applicationIdSuffix = if (betaStamp != null) ".dev.$betaStamp" else ".dev"
            val hasAlpha = defaultVersionName.contains("-alpha")
            if (versionNameOverride == null) {
                versionNameSuffix = when {
                    hasAlpha && betaStamp != null -> "-$betaStamp"
                    hasAlpha -> "-dev"
                    betaStamp != null -> "-alpha-$betaStamp"
                    else -> "-alpha"
                }
            }
            buildConfigField("boolean", "IS_DEV_FLAVOR", "true")
            buildConfigField("String", "DISTRIBUTION_FLAVOR", "\"dev\"")
            buildConfigField("boolean", "PRE_ENABLE_ALL_PLUGINS", "true")
            resValue("string", "app_name", betaAppLabel ?: "Madhumangal Dev")
            manifestPlaceholders["appLabel"] = betaAppLabel ?: "Madhumangal Dev"
            if (hasBetaSigning) {
                signingConfig = if (hasReleaseSigning) {
                    signingConfigs.getByName("release")
                } else {
                    signingConfigs.getByName("beta")
                }
            }
        }
        create("beta") {
            dimension = "channel"
            applicationIdSuffix = ".beta"
            buildConfigField("boolean", "IS_DEV_FLAVOR", "true")
            buildConfigField("String", "DISTRIBUTION_FLAVOR", "\"beta\"")
            buildConfigField("boolean", "PRE_ENABLE_ALL_PLUGINS", "true")
            resValue("string", "app_name", "Madhumangal Beta")
            manifestPlaceholders["appLabel"] = "Madhumangal Beta"
            signingConfig = if (hasBetaSigning) {
                signingConfigs.getByName("beta")
            } else {
                signingConfigs.getByName("debug")
            }
        }
        create("normal") {
            dimension = "channel"
            isDefault = true
            buildConfigField("boolean", "IS_DEV_FLAVOR", "false")
            buildConfigField("String", "DISTRIBUTION_FLAVOR", "\"normal\"")
            buildConfigField("boolean", "PRE_ENABLE_ALL_PLUGINS", "false")
            resValue("string", "app_name", "Madhumangal")
            manifestPlaceholders["appLabel"] = "@string/app_name"
            if (hasBetaSigning) {
                signingConfig = if (hasReleaseSigning) {
                    signingConfigs.getByName("release")
                } else {
                    signingConfigs.getByName("debug")
                }
            }
        }
    }

    if (enableAbiSplits) {
        splits {
            abi {
                isEnable = true
                reset()
                include("arm64-v8a", "armeabi-v7a", "x86_64", "x86")
                isUniversalApk = true
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            // Only assign buildType signingConfig when beta signing is inactive so AGP does not
            // override productFlavors.beta.signingConfig with debug or release signing.
            if (hasReleaseSigning && !hasBetaSigning) {
                signingConfig = signingConfigs.getByName("release")
            } else if (!hasBetaSigning) {
                signingConfig = signingConfigs.getByName("debug")
            }
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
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
    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
    testOptions {
        unitTests.isReturnDefaultValues = true
    }
    dependenciesInfo {
        includeInApk = false
        includeInBundle = false
    }
}

dependencies {
    implementation("dev.madhu.contract:contract-api")
    implementation(project(":core:plugin-api"))
    implementation(project(":core:kernel"))
    implementation(project(":core:audio"))
    implementation(project(":core:database"))
    implementation(project(":core:security"))
    implementation(project(":plugins:stt-vosk"))
    implementation(project(":plugins:stt-android"))
    implementation(project(":plugins:diarization-sherpa"))
    implementation(project(":plugins:voice-interrupter"))
    implementation(project(":plugins:action-calendar"))
    implementation(project(":plugins:action-alarm"))
    implementation(project(":plugins:action-bot-bridge"))
    implementation(project(":plugins:trigger-geofence"))
    implementation(project(":plugins:llm-gemini"))
    implementation(project(":plugins:llm-lan-spooler"))
    implementation(project(":plugins:llm-router"))
    implementation(project(":plugins:mode-policies"))
    implementation(project(":plugins:personalization"))
    implementation(project(":plugins:telemetry-optin"))

    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.activity.compose)

    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.ui)
    implementation(libs.androidx.ui.graphics)
    implementation(libs.androidx.ui.tooling.preview)
    implementation(libs.androidx.material3)
    implementation(libs.androidx.material.icons.extended)

    implementation(libs.hilt.android)
    ksp(libs.hilt.compiler)

    implementation(libs.androidx.datastore.preferences)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
    implementation(libs.androidx.media3.exoplayer)
    implementation(libs.androidx.work.runtime.ktx)
    implementation(libs.zxing.core)
    implementation(libs.androidx.camera.camera2)
    implementation(libs.androidx.camera.lifecycle)
    implementation(libs.androidx.camera.view)
    implementation(libs.vosk.android) { artifact { type = "aar" } }
    implementation(libs.jna) { artifact { type = "aar" } }
    implementation(libs.shizuku.api)
    implementation(libs.shizuku.provider)

    debugImplementation(libs.androidx.ui.tooling)
    testImplementation(libs.junit)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.robolectric)
}

fun exportFlavorDebugApk(
    projectRoot: File,
    buildDir: File,
    versionName: String,
    timestamp: String,
    flavor: String
): Boolean {
    val sharedDir = File(projectRoot, ".shared")
    if (!sharedDir.exists()) {
        sharedDir.mkdirs()
    }
    val apkDir = File(buildDir, "outputs/apk/$flavor/debug")
    val apkSource = apkDir.listFiles { f -> f.isFile && f.extension.equals("apk", ignoreCase = true) }
        ?.sortedByDescending { it.lastModified() }
        ?.firstOrNull()
    if (apkSource != null && apkSource.exists()) {
        val destFile = File(sharedDir, "Madhumangal_v${versionName}-${flavor}_${timestamp}.apk")
        apkSource.copyTo(destFile, overwrite = true)
        println("✅ [EXPORT] Successfully exported $flavor APK to: ${destFile.absolutePath} (${destFile.length() / 1024} KB)")
        return true
    }
    return false
}

tasks.register("exportCoreApkToShared") {
    description = "Exports the built core debug APK to .shared directory in the project root"
    doLast {
        val versionName = android.defaultConfig.versionName ?: "unknown"
        if (!exportFlavorDebugApk(rootDir, layout.buildDirectory.get().asFile, versionName, buildTimestamp, "core")) {
            println("⚠️ [EXPORT] Core APK source not found in outputs/apk/core/debug")
        }
    }
}

tasks.register("exportFullApkToShared") {
    description = "Exports the built full debug APK to .shared directory in the project root"
    doLast {
        val versionName = android.defaultConfig.versionName ?: "unknown"
        if (!exportFlavorDebugApk(rootDir, layout.buildDirectory.get().asFile, versionName, buildTimestamp, "full")) {
            println("⚠️ [EXPORT] Full APK source not found in outputs/apk/full/debug")
        }
    }
}

tasks.register("exportNormalApkToShared") {
    description = "Exports the built normal debug APK to .shared directory in the project root"
    doLast {
        val versionName = android.defaultConfig.versionName ?: "unknown"
        if (!exportFlavorDebugApk(rootDir, layout.buildDirectory.get().asFile, versionName, buildTimestamp, "normal")) {
            println("⚠️ [EXPORT] Normal APK source not found in outputs/apk/normal/debug")
        }
    }
}

tasks.register("exportApkToShared") {
    description = "Exports the built normal, core, and/or full debug APKs to .shared directory in the project root"
    doLast {
        val versionName = android.defaultConfig.versionName ?: "unknown"
        val buildDir = layout.buildDirectory.get().asFile
        val normalExported = exportFlavorDebugApk(rootDir, buildDir, versionName, buildTimestamp, "normal")
        val coreExported = exportFlavorDebugApk(rootDir, buildDir, versionName, buildTimestamp, "core")
        val fullExported = exportFlavorDebugApk(rootDir, buildDir, versionName, buildTimestamp, "full")
        if (!normalExported && !coreExported && !fullExported) {
            println("⚠️ [EXPORT] No debug APKs found in outputs/apk/{normal,core,full}/debug")
        }
    }
}

if (!enableAbiSplits) {
    tasks.matching { it.name == "assembleNormalDebug" }.configureEach {
        finalizedBy("exportNormalApkToShared")
    }
    tasks.matching { it.name == "assembleCoreDebug" }.configureEach {
        finalizedBy("exportCoreApkToShared")
    }
    tasks.matching { it.name == "assembleFullDebug" }.configureEach {
        finalizedBy("exportFullApkToShared")
    }
    tasks.matching { it.name == "assembleDebug" }.configureEach {
        finalizedBy("exportApkToShared")
    }
}
