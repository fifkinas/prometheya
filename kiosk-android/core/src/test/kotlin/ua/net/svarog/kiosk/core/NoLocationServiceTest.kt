package ua.net.svarog.kiosk.core

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * P-234: satellite location stays refused. The shell holds the location permission
 * for the access point's id alone, so no source of it may name a location service,
 * and the page gets no location from the WebView.
 */
class NoLocationServiceTest {
    private val root: File = generateSequence(File("").absoluteFile) { it.parentFile }
        .first { File(it, "app/src/main/AndroidManifest.xml").isFile }

    private val sources: List<File> = listOf("app", "core")
        .flatMap { File(root, "$it/src/main").walkTopDown().toList() }
        .filter { it.isFile && it.extension in setOf("kt", "java", "xml") }

    private fun naming(word: String) = sources.filter { word in it.readText() }.map { it.name }

    @Test
    fun `no source names a location service`() {
        assertTrue(sources.size > 20, "the sources were found: ${sources.size}")
        val services = listOf("LocationManager", "FusedLocation", "getLastKnownLocation", "requestLocationUpdates")
        for (word in services) assertEquals(emptyList(), naming(word), word)
    }

    @Test
    fun `the access point is never read by the call that hides its id`() {
        // Android strips the id from the answer of this one, whatever the app holds.
        assertEquals(emptyList(), naming("getNetworkCapabilities"))
    }

    @Test
    fun `the manifest asks for the place of the access point and for nothing beside it`() {
        val manifest = File(root, "app/src/main/AndroidManifest.xml").readText()
        for (permission in PlaceGrant.PERMISSIONS) assertTrue("\"$permission\"" in manifest, permission)
        for (never in listOf("ACCESS_BACKGROUND_LOCATION", "permission.CAMERA", "RECORD_AUDIO", "FOREGROUND_SERVICE_LOCATION")) {
            assertTrue(never !in manifest, never)
        }
    }

    @Test
    fun `the page gets no location`() {
        val activity = sources.first { it.name == "KioskActivity.kt" }.readText()
        assertTrue("setGeolocationEnabled(false)" in activity)
    }
}
