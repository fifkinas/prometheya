package ua.net.svarog.kiosk

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import ua.net.svarog.kiosk.core.Origin

/**
 * «Т-14e»: the release build serves the plant's origin and nothing else, whatever
 * the smoke's properties say. CI runs it with both set:
 *
 *     gradle :app:testReleaseUnitTest -PkioskOrigin=http://10.0.2.2:8765 -PkioskVersionCode=7
 *
 * so a build file that let either reach the release variant fails here.
 */
class ReleaseOriginTest {
    @Test
    fun `a release build serves only the plant's origin`() {
        assertFalse(BuildConfig.DEBUG)
        assertEquals("https://svarog.net.ua", BuildConfig.ORIGIN)
        val origin = Origin.parse(BuildConfig.ORIGIN, emulatorCleartext = BuildConfig.DEBUG)
        assertFalse(origin.cleartext)
        // The way Kiosk.init parses it: in a release build no cleartext origin passes at all.
        assertFailsWith<IllegalArgumentException> {
            Origin.parse("http://10.0.2.2:8765", emulatorCleartext = BuildConfig.DEBUG)
        }
    }

    @Test
    fun `a release build keeps the version the build file names`() {
        // -PkioskVersionCode is for the smoke's second debug APK only.
        assertFalse(BuildConfig.VERSION_CODE == 7)
    }
}
