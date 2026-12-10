import org.jetbrains.kotlin.gradle.dsl.JvmTarget

// Plain Kotlin on the JVM: everything here is tested without Android.
plugins {
    id("org.jetbrains.kotlin.jvm")
}

java {
    sourceCompatibility = JavaVersion.VERSION_17
    targetCompatibility = JavaVersion.VERSION_17
}

kotlin {
    compilerOptions { jvmTarget.set(JvmTarget.JVM_17) }
}

dependencies {
    testImplementation(kotlin("test"))
}

tasks.test {
    useJUnitPlatform()
    testLogging { events("failed") }
}

// «Т-14e»: the restriction list as the emulator smoke checks it on the device.
tasks.register<JavaExec>("printRestrictions") {
    description = "Prints Restrictions.always(sdk, release), one per line."
    classpath = sourceSets["test"].runtimeClasspath
    mainClass.set("ua.net.svarog.kiosk.core.PrintRestrictionsKt")
    args(findProperty("sdk")?.toString() ?: "34", findProperty("release")?.toString() ?: "false")
}
