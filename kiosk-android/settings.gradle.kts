// The tablet's own kiosk shell («Т-14», docs/stations.md «The tablet's own shell»).
//
// No Gradle wrapper is committed (no binary nobody here can read): CI installs
// one pinned Gradle version and calls it directly, and a local build uses the
// same version -- `.github/workflows/kiosk-android.yml` names it.

pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}

rootProject.name = "prometheya-kiosk"

// `core` is plain Kotlin on the JVM: the plan clock, the message codec, the PIN
// door, the scanner test. Its tests need no Android. `app` is the shell itself.
include(":core", ":app")
