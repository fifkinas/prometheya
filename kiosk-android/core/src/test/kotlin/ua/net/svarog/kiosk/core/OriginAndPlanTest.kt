package ua.net.svarog.kiosk.core

import java.io.ByteArrayInputStream
import java.time.Instant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class OriginAndPlanTest {
    private val origin = Origin.parse("https://svarog.net.ua")

    @Test
    fun `only the station page may speak to the bridge`() {
        assertTrue(origin.ownsPath("https://svarog.net.ua/station", "/station"))
        assertTrue(origin.ownsPath("https://svarog.net.ua/station/w1_0?x=1#y", "/station"))
        assertFalse(origin.ownsPath("https://svarog.net.ua/stationx", "/station"))
        assertFalse(origin.ownsPath("https://svarog.net.ua/vault/", "/station"))
        assertFalse(origin.ownsPath("https://svarog.net.ua/", "/station"))
        assertFalse(origin.ownsPath("https://svarog.net.ua/station/../vault/", "/station"))
        assertFalse(origin.ownsPath("https://svarog.net.ua/station/%2e%2e/vault/", "/station"))
        assertFalse(origin.ownsPath("https://evil.com/station", "/station"))
        assertFalse(origin.ownsPath(null, "/station"))
    }

    @Test
    fun `only our https origin is ours`() {
        assertTrue(origin.owns("https://svarog.net.ua/station"))
        assertTrue(origin.owns("https://SVAROG.net.ua:443/w/abc?x=1#y"))
        assertFalse(origin.owns("http://svarog.net.ua/station"))
        assertFalse(origin.owns("https://svarog.net.ua.evil.com/"))
        assertFalse(origin.owns("https://evil.com/?https://svarog.net.ua"))
        assertFalse(origin.owns("https://svarog.net.ua@evil.com/"))
        assertFalse(origin.owns("https://user@svarog.net.ua/"))
        assertFalse(origin.owns("https://svarog.net.ua:8443/"))
        assertFalse(origin.owns("javascript:alert(1)"))
        assertFalse(origin.owns("intent://scan/#Intent;scheme=zxing;end"))
        assertFalse(origin.owns("file:///sdcard/x.html"))
        assertFalse(origin.owns("data:text/html,hi"))
        assertFalse(origin.owns("about:blank"))
        assertFalse(origin.owns(null))
        assertFalse(origin.owns("https://exa mple"))
    }

    @Test
    fun `the build origin is a scheme and a host only`() {
        assertEquals("https://svarog.net.ua", origin.text)
        assertEquals("https://staging.svarog.net.ua:8443", Origin.parse("https://staging.svarog.net.ua:8443").text)
        assertFailsWith<IllegalArgumentException> { Origin.parse("http://svarog.net.ua") }
        assertFailsWith<IllegalArgumentException> { Origin.parse("https://svarog.net.ua/station") }
        assertFailsWith<IllegalArgumentException> { Origin.parse("https://a@svarog.net.ua") }
        assertFailsWith<IllegalArgumentException> { origin.resolve("//evil.com/x") }
        assertEquals("https://svarog.net.ua/kiosk/a.apk", origin.resolve("/kiosk/a.apk"))
    }

    @Test
    fun `a shell offer names a kiosk apk and a full hash`() {
        val sha = "ab".repeat(32)
        val offer = assertNotNull(ShellOffer.decode(mapOf("version_code" to 3L, "sha256" to sha.uppercase())))
        assertEquals(ShellOffer(3, sha, ShellOffer.DEFAULT_PATH), offer)
        assertTrue(offer.isNewerThan(2))
        assertFalse(offer.isNewerThan(3))
        assertNull(ShellOffer.decode(mapOf("version_code" to 3L, "sha256" to "ab")))
        assertNull(ShellOffer.decode(mapOf("version_code" to 3L, "sha256" to sha, "path" to "/kiosk/../x.apk")))
        assertNull(ShellOffer.decode(mapOf("version_code" to 3L, "sha256" to sha, "path" to "https://evil.com/x.apk")))
        assertNull(ShellOffer.decode(mapOf("version_code" to 3L, "sha256" to sha, "path" to "/other/x.apk")))
        assertNull(ShellOffer.decode(mapOf("version_code" to 0L, "sha256" to sha)))
    }

    @Test
    fun `an update waits for a dark screen or a free table`() {
        assertTrue(Updates.mayInstall(screenDark = true, seated = true))
        assertTrue(Updates.mayInstall(screenDark = false, seated = false))
        assertFalse(Updates.mayInstall(screenDark = false, seated = true))
        assertFalse(Updates.mayInstall(screenDark = false, seated = null))
    }

    @Test
    fun `sha256 of a stream`() {
        assertEquals(
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            Updates.sha256Hex(ByteArrayInputStream("abc".toByteArray())),
        )
    }

    @Test
    fun `a plan keeps only the parts it can use`() {
        val plan = KioskPlan.decode(
            mapOf(
                "screen" to mapOf("want" to "on"),
                "shell" to mapOf("version_code" to 2L),
                "usb" to mapOf("ignore" to listOf("1A86:7523", "nonsense", 5L)),
            ),
            Instant.parse("2026-11-16T10:00:00Z"),
        )
        assertNotNull(plan.screen)
        assertNull(plan.shell)
        assertNull(plan.pin)
        assertEquals(setOf("1a86:7523"), plan.usbIgnore)
    }
}
