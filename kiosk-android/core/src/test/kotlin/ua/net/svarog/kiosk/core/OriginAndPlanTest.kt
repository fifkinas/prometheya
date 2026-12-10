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
        assertFalse(origin.cleartext)
    }

    @Test
    fun `cleartext is the debug emulator origin alone`() {
        // «Т-14e»: a release build parses with the flag off, so no http origin passes.
        assertFailsWith<IllegalArgumentException> { Origin.parse("http://10.0.2.2:8765") }
        assertFailsWith<IllegalArgumentException> { Origin.parse("http://svarog.net.ua", emulatorCleartext = true) }
        assertFailsWith<IllegalArgumentException> { Origin.parse("http://192.168.0.109:80", emulatorCleartext = true) }
        assertFailsWith<IllegalArgumentException> { Origin.parse("http://10.0.2.2", emulatorCleartext = true) }
        assertFailsWith<IllegalArgumentException> { Origin.parse("http://10.0.2.2:8765/station", emulatorCleartext = true) }
        assertFailsWith<IllegalArgumentException> { Origin.parse("ftp://10.0.2.2:8765", emulatorCleartext = true) }
        val stub = Origin.parse("http://10.0.2.2:8765", emulatorCleartext = true)
        assertTrue(stub.cleartext)
        assertEquals("http://10.0.2.2:8765", stub.text)
        assertTrue(stub.mayLoad("http://10.0.2.2:8765/station/w1_0"))
        assertFalse(stub.mayLoad("http://10.0.2.2:8765/panel"))
        assertFalse(stub.mayLoad("https://10.0.2.2:8765/station"))
        assertFalse(stub.mayLoad("http://10.0.2.2:8766/station"))
        assertFalse(stub.owns("http://10.0.2.2/station"))
        assertFalse(origin.owns("http://10.0.2.2:8765/station"))
        // An https origin is unchanged by the flag.
        assertEquals(origin.text, Origin.parse("https://svarog.net.ua", emulatorCleartext = true).text)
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
                "usb" to mapOf("ignore" to listOf("1A86:7523", "nonsense", 5L)),
                "shell_mark" to "s:7f3a",
            ),
            Instant.parse("2026-11-16T10:00:00Z"),
        )
        assertNotNull(plan.screen)
        assertEquals(setOf("1a86:7523"), plan.usbIgnore)
        assertEquals("s:7f3a", plan.shellMark)
    }

    @Test
    fun `a plan ignores the pin and the shell offer the page sends`() {
        // P-154 D2.1: the PIN record and the update offer arrive only by the shell's own request.
        val sha = "ab".repeat(32)
        val plan = KioskPlan.decode(
            mapOf(
                "pin" to mapOf("salt" to "00".repeat(16), "hash" to "11".repeat(32), "iterations" to 600_000L),
                "shell" to mapOf("version_code" to 9L, "sha256" to sha),
            ),
            Instant.parse("2026-11-16T10:00:00Z"),
        )
        assertEquals(KioskPlan(screen = null, usbIgnore = null, shellMark = null), plan)
    }

    @Test
    fun `a shell mark is short and plain or it is not taken`() {
        val at = Instant.parse("2026-11-16T10:00:00Z")
        assertNull(KioskPlan.decode(mapOf("shell_mark" to ""), at).shellMark)
        assertNull(KioskPlan.decode(mapOf("shell_mark" to "a".repeat(65)), at).shellMark)
        assertNull(KioskPlan.decode(mapOf("shell_mark" to "a b"), at).shellMark)
        assertNull(KioskPlan.decode(mapOf("shell_mark" to 5L), at).shellMark)
        assertEquals("x", KioskPlan.decode(mapOf("shell_mark" to "x"), at).shellMark)
    }

    @Test
    fun `a pin record and a shell offer survive their own encoding`() {
        val pin = assertNotNull(
            PinRecord.decode(mapOf("salt" to "0a".repeat(16), "hash" to "ff".repeat(32), "iterations" to 600_000L)),
        )
        assertEquals(pin, PinRecord.decode(pin.encode()))
        val offer = ShellOffer(4, "cd".repeat(32), "/kiosk/prometheya-kiosk.apk")
        assertEquals(offer, ShellOffer.decode(offer.encode()))
    }
}
