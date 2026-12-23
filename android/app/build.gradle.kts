import groovy.json.JsonSlurper
import java.io.File

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Coordinate versionName & versionCode directly from root ../version.json
val rootVersionFile = File(rootProject.projectDir.parentFile, "version.json")
val versionMeta: Map<String, Any> = if (rootVersionFile.exists()) {
    @Suppress("UNCHECKED_CAST")
    JsonSlurper().parseText(rootVersionFile.readText(Charsets.UTF_8)) as Map<String, Any>
} else {
    mapOf("version" to "1.0.0", "android_version_code" to 10000)
}
val appVersionName: String = (versionMeta["version"] as? String) ?: "1.0.0"
val appVersionCode: Int = (versionMeta["android_version_code"] as? Number)?.toInt() ?: 10000

android {
    namespace = "com.avelincode.app"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.avelincode.app"
        minSdk = 24
        targetSdk = 35
        versionCode = appVersionCode
        versionName = appVersionName
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"

        // Embedded public GitHub Release endpoints — zero GitHub login or token required
        buildConfigField(
            "String",
            "STABLE_MANIFEST_URL",
            "\"https://github.com/bassindo00-prog/AVELINCODE/releases/latest/download/update-manifest.json\""
        )
        buildConfigField(
            "String",
            "RELEASES_API_URL",
            "\"https://api.github.com/repos/bassindo00-prog/AVELINCODE/releases\""
        )
    }

    signingConfigs {
        create("release") {
            val ksPath = System.getenv("ANDROID_KEYSTORE_PATH")
            if (!ksPath.isNullOrBlank() && File(ksPath).exists()) {
                storeFile = File(ksPath)
                storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD") ?: ""
                keyAlias = System.getenv("ANDROID_KEY_ALIAS") ?: ""
                keyPassword = System.getenv("ANDROID_KEY_PASSWORD") ?: ""
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            val ksPath = System.getenv("ANDROID_KEYSTORE_PATH")
            signingConfig = if (!ksPath.isNullOrBlank() && File(ksPath).exists()) {
                signingConfigs.getByName("release")
            } else {
                signingConfigs.getByName("debug")
            }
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
        buildConfig = true
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.google.android.material:material:1.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
}
