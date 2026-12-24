import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// The one origin the shell serves (P-145 «Brief 3K»): https://svarog.net.ua in
// a release build, always, and by default in a debug one. A debug build may be
// pointed at another https origin for a staging run:
//     gradle :app:assembleDebug -PkioskOrigin=https://staging.example
// or, for the emulator smoke in CI («Т-14e», scripts/station-tablet/emulator_smoke.sh),
// at the runner as the emulator sees it, the one cleartext origin there is:
//     gradle :app:assembleDebug -PkioskOrigin=http://10.0.2.2:8765
// Only that debug build gets the network-security file that lets cleartext
// reach 10.0.2.2 (src/debug/res/xml/network_security_emulator.xml); every
// other build, every release among them, keeps https-only. The release build
// reads neither property: the CI job builds it with both set and checks it.
val productionOrigin = "https://svarog.net.ua"
val debugOrigin: String = (findProperty("kioskOrigin") as String?)?.trim()?.trimEnd('/') ?: productionOrigin
val emulatorOrigin = Regex("^http://10\\.0\\.2\\.2:[0-9]{1,5}$").matches(debugOrigin)
require(emulatorOrigin || Regex("^https://[a-z0-9.-]+(:[0-9]{1,5})?$").matches(debugOrigin)) {
    "kioskOrigin must be https://host[:port] or http://10.0.2.2:port with nothing after it, got: $debugOrigin"
}

// «Т-14e»: the smoke's second debug APK carries a higher versionCode, so the shell
// has an update to take (-PkioskVersionCode=1000). Debug only; a release keeps defaultConfig's.
val debugVersionCode: Int? = (findProperty("kioskVersionCode") as String?)?.trim()?.let {
    requireNotNull(it.toIntOrNull()?.takeIf { code -> code > 0 }) { "kioskVersionCode must be a positive integer, got: $it" }
}

android {
    namespace = "ua.net.svarog.kiosk"
    compileSdk = 34

    defaultConfig {
        applicationId = "ua.net.svarog.kiosk"
        minSdk = 28
        targetSdk = 34
        versionCode = 2
        versionName = "1.1.0"
        buildConfigField("String", "ORIGIN", "\"$productionOrigin\"")
        manifestPlaceholders["networkSecurityConfig"] = "@xml/network_security"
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
            if (emulatorOrigin) {
                manifestPlaceholders["networkSecurityConfig"] = "@xml/network_security_emulator"
            }
        }
        getByName("release") {
            isMinifyEnabled = false
            // Signed by the owner's key outside this build file; no signingConfig here.
            buildConfigField("String", "ORIGIN", "\"$productionOrigin\"")
            manifestPlaceholders["networkSecurityConfig"] = "@xml/network_security"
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

androidComponents {
    onVariants(selector().withBuildType("debug")) { variant ->
        debugVersionCode?.let { code -> variant.outputs.forEach { it.versionCode.set(code) } }
    }
}

dependencies {
    implementation(project(":core"))
    implementation("androidx.webkit:webkit:1.11.0")
    // The app's JVM tests: platform constants only, answered by the android.jar stubs.
    testImplementation(kotlin("test-junit"))
}
