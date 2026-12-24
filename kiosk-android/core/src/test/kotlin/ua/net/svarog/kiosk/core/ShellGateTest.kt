package ua.net.svarog.kiosk.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** P-154 D1.1, D1.2, D2.3, D2.4, D2.5: the gates of the shell's second pass, as tables. */
class ShellGateTest {
    private val origin = Origin.parse("https://svarog.net.ua")

    @Test
    fun `a main-frame document loads only under the station path`() {
        val allowed = listOf(
            "https://svarog.net.ua/station",
            "https://svarog.net.ua/station/",
            "https://svarog.net.ua/station/w1_0",
            "https://svarog.net.ua/station/w1_0?x=1#top",
            "https://svarog.net.ua/station?unlock=1",
            "https://SVAROG.NET.UA:443/station/a1_2",
            "https://svarog.net.ua/station/./w1_0",
        )
        val refused = listOf(
            "https://svarog.net.ua/",
            "https://svarog.net.ua",
            "https://svarog.net.ua/vault/",
            "https://svarog.net.ua/vault/#/login",
            "https://svarog.net.ua/panel",
            "https://svarog.net.ua/instructions",
            "https://svarog.net.ua/api/v1/media/uploads/a.html",
            "https://svarog.net.ua/stationx",
            "https://svarog.net.ua/station.html",
            "https://svarog.net.ua/STATION",
            "https://svarog.net.ua//station",
            "https://svarog.net.ua/station/../vault/",
            "https://svarog.net.ua/station/%2e%2e/vault/",
            "https://svarog.net.ua/station/%2E%2E/vault/",
            "https://svarog.net.ua/station;x",
            "https://svarog.net.ua/x/station",
            "http://svarog.net.ua/station",
            "https://svarog.net.ua:8443/station",
            "https://user@svarog.net.ua/station",
            "https://svarog.net.ua.evil.com/station",
            "https://evil.com/station",
            "javascript:location='/station'",
            "data:text/html,<a href=/station>x</a>",
            "about:blank",
            "blob:https://svarog.net.ua/1234",
            "",
            null,
        )
        for (url in allowed) assertTrue(origin.mayLoad(url), "should load: $url")
        for (url in refused) assertFalse(origin.mayLoad(url), "should be refused: $url")
    }

    @Test
    fun `the restrictions are exactly the plan's list`() {
        val release = Restrictions.always(sdk = 34, release = true)
        assertEquals(
            listOf(
                "no_safe_boot", "no_add_user", "no_physical_media", "no_usb_file_transfer",
                "no_install_unknown_sources", "no_factory_reset", "no_network_reset", "no_config_date_time",
                "no_modify_accounts", "no_config_credentials", "no_control_apps", "no_config_vpn",
                "no_system_error_dialogs", "no_create_windows", "disallow_config_private_dns",
                "no_config_location", "no_debugging_features",
            ),
            release,
        )
        assertEquals(release.size, release.toSet().size)
    }

    @Test
    fun `private dns from Android 10, location from Android 11 and debugging in a release build only`() {
        assertFalse(Restrictions.CONFIG_PRIVATE_DNS in Restrictions.always(sdk = 28, release = true))
        assertTrue(Restrictions.CONFIG_PRIVATE_DNS in Restrictions.always(sdk = 29, release = true))
        assertFalse(Restrictions.CONFIG_LOCATION in Restrictions.always(sdk = 29, release = true))
        assertTrue(Restrictions.CONFIG_LOCATION in Restrictions.always(sdk = 30, release = true))
        assertFalse(Restrictions.DEBUGGING_FEATURES in Restrictions.always(sdk = 34, release = false))
        assertEquals(14, Restrictions.always(sdk = 28, release = false).size)
        // Retire lifts everything the list can ever hold, on any build.
        assertEquals(Restrictions.always(34, true), Restrictions.everything(34))
        assertTrue(Restrictions.always(34, false).all { it in Restrictions.everything(34) })
    }

    @Test
    fun `the restrictions that must never be set are absent on every build`() {
        assertEquals(
            setOf(
                "no_install_apps", "no_adjust_volume", "no_config_wifi", "no_config_bluetooth",
                "no_change_wifi_state", "no_add_wifi_config",
            ),
            Restrictions.NEVER,
        )
        for (sdk in 28..35) {
            for (release in listOf(true, false)) {
                val list = Restrictions.always(sdk, release)
                assertTrue(list.none { it in Restrictions.NEVER }, "sdk $sdk release $release: $list")
            }
            assertTrue(Restrictions.everything(sdk).none { it in Restrictions.NEVER })
        }
    }

    @Test
    fun `a page reboot waits ten minutes after the previous one, either way the clock moved`() {
        val floor = Floors.PAGE_REBOOT
        val t = 1_800_000_000_000L
        assertTrue(floor.allows(0, t))
        assertFalse(floor.allows(t, t))
        assertFalse(floor.allows(t, t + 599_999))
        assertTrue(floor.allows(t, t + 600_000))
        // The previous reboot kept across the reboot, the clock set back by network time a little.
        assertFalse(floor.allows(t, t - 60_000))
        assertTrue(floor.allows(t, t - 3_600_000))
    }

    @Test
    fun `a usb pulse once a minute`() {
        val floor = Floors.USB_PULSE
        assertTrue(floor.allows(0, 5_000))
        assertFalse(floor.allows(5_000, 64_999))
        assertTrue(floor.allows(5_000, 65_000))
    }

    @Test
    fun `a new shell mark asks at once, then not oftener than every twenty seconds`() {
        val gate = MarkGate()
        assertEquals(0L, gate.onMark("a", 100_000))
        gate.asked(100_000)
        assertNull(gate.onMark("a", 101_000), "the same mark again asks nothing")
        assertEquals(15_000L, gate.onMark("b", 105_000), "a new mark inside the floor waits for its end")
        gate.asked(120_000)
        assertNull(gate.onMark("b", 125_000))
        assertEquals(0L, gate.onMark("c", 140_000))
        gate.failed()
        assertEquals(0L, gate.onMark("c", 200_000), "a mark whose ask failed is asked again")
    }

    @Test
    fun `the retire button acts only after three seconds held`() {
        val hold = Hold()
        assertFalse(hold.complete(0))
        hold.press(10_000)
        assertTrue(hold.pressed)
        assertFalse(hold.complete(12_999))
        assertTrue(hold.complete(13_000))
        hold.release()
        assertFalse(hold.complete(20_000))
        hold.press(30_000)
        hold.release()
        assertFalse(hold.complete(40_000), "a press let go early never completes later")
    }

    @Test
    fun `the retire card lives ten minutes on the boot clock`() {
        val card = RetireCard("c1", 50_000)
        assertFalse(card.expired(50_000))
        assertFalse(card.expired(50_000 + 599_999))
        assertTrue(card.expired(50_000 + 600_000))
        // A reboot restarts the boot clock below the card's start: the card is void.
        assertTrue(card.expired(1_000))
    }

    @Test
    fun `one command id is acted on once`() {
        val seen = SeenCommands(keep = 2)
        assertTrue(seen.firstTime("a"))
        assertFalse(seen.firstTime("a"))
        assertTrue(seen.firstTime("b"))
        assertTrue(seen.firstTime("c"))
        assertTrue(seen.firstTime("a"), "the oldest falls out of a full memory")
    }

    @Test
    fun `the wifi form connects only with a name and a WPA2 passphrase`() {
        assertTrue(WifiCard.canConnect("Svarog-Plant", "12345678"))
        assertTrue(WifiCard.canConnect("Цех 2", "abcdefgh"))
        assertTrue(WifiCard.canConnect("x", "a".repeat(63)))
        assertTrue(WifiCard.canConnect("x", "0123456789abcdef".repeat(4)))
        assertFalse(WifiCard.canConnect("", "12345678"))
        assertFalse(WifiCard.canConnect("   ", "12345678"))
        assertFalse(WifiCard.canConnect("x", "1234567"))
        assertFalse(WifiCard.canConnect("x", "g".repeat(64)), "64 characters must be the hex key")
        assertFalse(WifiCard.canConnect("x", "пароль-123"), "a WPA2 passphrase is printable ASCII")
        assertFalse(WifiCard.canConnect("ж".repeat(17), "12345678"), "34 bytes is past the 32 an SSID holds")
        assertTrue(WifiCard.canConnect("ж".repeat(16), "12345678"))
    }

    @Test
    fun `the wifi card connects, times out after thirty seconds, or names the refusal`() {
        var state: WifiCard.State = WifiCard.State.Form
        assertNull(WifiCard.connect(state, "Plant", "short", 0))
        val connecting = WifiCard.connect(state, "Plant", "12345678", 1_000)
        assertEquals(WifiCard.State.Connecting("Plant", 31_000), connecting)
        state = connecting!!
        assertNull(WifiCard.connect(state, "Plant", "12345678", 2_000), "no second press while connecting")
        assertFalse(WifiCard.connectEnabled(state, "Plant", "12345678"))
        state = WifiCard.added(state, null)
        assertIs<WifiCard.State.Connecting>(state)
        assertIs<WifiCard.State.Connecting>(WifiCard.tick(state, 30_999))
        assertEquals(WifiCard.State.TimedOut("Plant"), WifiCard.tick(state, 31_000))
        assertEquals(WifiCard.State.Rejected("Plant", 3), WifiCard.added(state, 3))
        // After a result line the form may try again.
        assertTrue(WifiCard.connectEnabled(WifiCard.State.TimedOut("Plant"), "Plant", "12345678"))
        assertEquals(WifiCard.State.Form, WifiCard.added(WifiCard.State.Form, 5), "a late answer changes no form")
    }

    @Test
    fun `the wifi values are quoted as Android wants them`() {
        assertEquals("\"Цех 2\"", WifiCard.ssidLiteral("Цех 2"))
        assertEquals("\"12345678\"", WifiCard.pskLiteral("12345678"))
        val hex = "0123456789ABCDEF".repeat(4)
        assertEquals(hex.lowercase(), WifiCard.pskLiteral(hex))
    }
}
