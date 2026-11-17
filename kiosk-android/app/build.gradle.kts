import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// The one origin the shell serves (P-145 «Brief 3K»): https://svarog.net.ua in
// a release build, always, and by default in a debug one. A debug build may be
// pointed at another https origin for a staging run:
//     gradle :app:assembleDebug -PkioskOrigin=https://staging.example
// Cleartext stays off in both.
val productionOrigin = "https://svarog.net.ua"
val debugOrigin: String = (findProperty("kioskOrigin") as String?)?.trim()?.trimEnd('/') ?: productionOrigin
require(Regex("^https://[a-z0-9.-]+(:[0-9]{1,5})?$").matches(debugOrigin)) {
    "kioskOrigin must be https://host[:port] with nothing after it, got: $debugOrigin"
}

android {
    namespace = "ua.net.svarog.kiosk"
    compileSdk = 34

    defaultConfig {
        applicationId = "ua.net.svarog.kiosk"
        minSdk = 28
        targetSdk = 34
        versionCode = 1
        versionName = "1.0.0"
        buildConfigField("String", "ORIGIN", "\"$productionOrigin\"")
    }

    signingConfigs {
        // The bench's debug key, committed on purpose (P-144 D11): it is not a
        // secret and it keeps every debug build updatable over the last one.
        // «android» is the stock debug password every Android toolchain uses.
        // The release key is the owner's, made by him, and never in this tree.
        getByName("debug") {
            storeFile = file("debug.keystore")
            storeType = "pkcs12"
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
    }

    buildTypes {
        getByName("debug") {
            signingConfig = signingConfigs.getByName("debug")
            buildConfigField("String", "ORIGIN", "\"$debugOrigin\"")
        }
        getByName("release") {
            isMinifyEnabled = false
            // Signed by the owner's key outside this build file; no signingConfig here.
            buildConfigField("String", "ORIGIN", "\"$productionOrigin\"")
        }
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

kotlin {
    compilerOptions { jvmTarget.set(JvmTarget.JVM_17) }
}

dependencies {
    implementation(project(":core"))
    implementation("androidx.webkit:webkit:1.11.0")
    // The app's JVM tests: platform constants only, answered by the android.jar stubs.
    testImplementation(kotlin("test-junit"))
}
