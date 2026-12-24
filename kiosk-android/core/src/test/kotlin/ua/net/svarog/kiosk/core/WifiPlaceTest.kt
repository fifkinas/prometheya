package ua.net.svarog.kiosk.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** «Т-17a» (P-234 D1, A3-A7): the access point's id, its states, its two ways, its gate and its age. */
class WifiPlaceTest {
    private val unitA = WifiPlace.Raw(joined = true, bssid = "9C:53:22:0A:1B:2C", rssi = -51, freq = 5180)
    private val unitB = WifiPlace.Raw(joined = true, bssid = "9c:53:22:0a:1b:40", rssi = -60, freq = 2437)
    private val hidden = WifiPlace.Raw(joined = true, bssid = WifiPlace.PLACEHOLDER, rssi = -51, freq = 5180)

    private fun WifiPlaceKeeper.front(nowMs: Long, raw: WifiPlace.Raw?) = read(true, true, nowMs) { raw }

    private fun WifiPlaceKeeper.says(nowMs: Long) = report(nowMs, grant = true, canGrant = true, locOn = true)

    @Test
    fun `an id is six pairs of hex digits, in lower case`() {
        assertEquals("9c:53:22:0a:1b:2c", WifiPlace.id(" 9C:53:22:0A:1B:2C "))
        for (bad in listOf(null, "", "any", "9c:53:22:0a:1b", "9c-53-22-0a-1b-2c", "9c:53:22:0a:1b:2g", "00:00:00:00:00:00")) {
            assertNull(WifiPlace.id(bad), "$bad")
        }
        assertNull(WifiPlace.id(WifiPlace.PLACEHOLDER), "Android's placeholder is no id")
    }

    @Test
    fun `the states a read made in front can give`() {
        fun state(raw: WifiPlace.Raw?) = WifiPlace.judge(raw, WifiPlace.Via.READ, 1).state
        assertEquals(WifiPlace.State.OK, state(unitA))
        assertEquals(WifiPlace.State.REFUSED, state(hidden))
        assertEquals(WifiPlace.State.REFUSED, state(null), "Android threw")
        assertEquals(WifiPlace.State.REFUSED, state(unitA.copy(bssid = "any")), "an id of another shape")
        assertEquals(WifiPlace.State.NO_WIFI, state(WifiPlace.Raw.NOT_JOINED))
        assertEquals(WifiPlace.State.NO_WIFI, state(hidden.copy(joined = false)), "the connection decides, not the id")
        assertEquals(WifiPlace.State.NO_WIFI, state(unitA.copy(bssid = null)))
        assertEquals(WifiPlace.State.NO_WIFI, state(unitA.copy(bssid = "00:00:00:00:00:00")))
    }

    @Test
    fun `the object as both roads carry it`() {
        val keeper = WifiPlaceKeeper(sdk = 36)
        keeper.front(10_000, unitA)
        assertEquals(
            """{"state":"ok","via":"read","id":"9c:53:22:0a:1b:2c","rssi":-51,"freq":5180,"age":4,""" +
                """"grant":true,"can_grant":false,"loc_on":null}""",
            Json.write(keeper.report(14_999, grant = true, canGrant = false, locOn = null)),
        )
    }

    @Test
    fun `the id, the signal and the band come only with ok`() {
        val keeper = WifiPlaceKeeper(sdk = 34)
        keeper.front(1_000, hidden)
        val refused = keeper.report(1_000, grant = false, canGrant = true, locOn = false)!!
        assertEquals("refused", refused["state"])
        assertEquals(listOf(null, null, null), listOf(refused["id"], refused["rssi"], refused["freq"]))
        assertEquals(listOf<Any?>(false, true, false), listOf(refused["grant"], refused["can_grant"], refused["loc_on"]))
        keeper.front(2_000, WifiPlace.Raw.NOT_JOINED)
        assertEquals("no_wifi", keeper.says(2_000)!!["state"])
        // Android's «unknown» signal and frequency are said as nothing.
        keeper.front(3_000, unitA.copy(rssi = -127, freq = -1))
        val bare = keeper.says(3_000)!!
        assertEquals(listOf("ok", null, null), listOf(bare["state"], bare["rssi"], bare["freq"]))
    }

    /** A4: the one gate, whoever asks. */
    @Test
    fun `nothing is read unless the screen is lit and the shell in front`() {
        data class Row(val name: String, val interactive: Boolean, val resumed: Boolean, val reads: Boolean)
        val table = listOf(
            Row("lit and in front", interactive = true, resumed = true, reads = true),
            Row("lit, another app in front: the ten-minute window after Home", interactive = true, resumed = false, reads = false),
            Row("dark", interactive = false, resumed = false, reads = false),
            Row("the boundary to dark: the panel is off, the activity not paused yet", interactive = false, resumed = true, reads = false),
        )
        for (row in table) {
            val keeper = WifiPlaceKeeper(sdk = 34)
            keeper.front(1_000, unitA)
            var asked = false
            keeper.read(row.interactive, row.resumed, 61_000) { asked = true; unitB }
            keeper.told(row.interactive, row.resumed, 61_000, unitB)
            assertEquals(row.reads, asked, row.name)
            val said = keeper.says(61_000)!!
            assertEquals(WifiPlace.id((if (row.reads) unitB else unitA).bssid), said["id"], row.name)
            assertEquals(if (row.reads) 0L else 60L, said["age"], row.name)
        }
    }

    @Test
    fun `a night in the dark keeps the place and lets it grow old`() {
        val keeper = WifiPlaceKeeper(sdk = 34)
        keeper.front(0, unitA)
        for (minute in 5L..600L step 5) keeper.read(false, false, minute * 60_000) { hidden }
        val said = keeper.says(600 * 60_000L)!!
        assertEquals(listOf<Any?>("ok", "9c:53:22:0a:1b:2c", 36_000L), listOf(said["state"], said["id"], said["age"]))
    }

    @Test
    fun `nothing is said before the first reading made in front`() {
        val keeper = WifiPlaceKeeper(sdk = 34)
        assertNull(keeper.says(1_000))
        keeper.read(true, false, 2_000) { unitA }
        assertNull(keeper.says(2_000))
        keeper.front(3_000, null)
        assertEquals("refused", keeper.says(3_000)!!["state"])
    }

    /** A3: Android refuses now and then on a lit screen; that is not a move. */
    @Test
    fun `an id younger than ninety seconds outlives a refusal`() {
        val keeper = WifiPlaceKeeper(sdk = 34)
        keeper.front(0, unitA)
        keeper.front(89_999, hidden)
        assertEquals(listOf<Any?>("ok", 89L), keeper.says(89_999)!!.let { listOf(it["state"], it["age"]) })
        keeper.front(90_000, hidden)
        assertEquals("refused", keeper.says(90_000)!!["state"])
        // Leaving Wi-Fi is no refusal: it is said at once.
        keeper.front(100_000, unitA)
        keeper.front(101_000, WifiPlace.Raw.NOT_JOINED)
        assertEquals("no_wifi", keeper.says(101_000)!!["state"])
    }

    @Test
    fun `via names the way that saw the unit first`() {
        val keeper = WifiPlaceKeeper(sdk = 34)
        keeper.told(true, true, 1_000, unitA)
        keeper.front(4_000, unitA)
        assertEquals(listOf<Any?>("callback", 0L), keeper.says(4_000)!!.let { listOf(it["via"], it["age"]) })
        // Carried to another unit with no notice: the question found it.
        keeper.front(60_000, unitB)
        assertEquals("read", keeper.says(60_000)!!["via"])
        // Carried back, and this time Android said so.
        keeper.told(true, true, 70_000, unitA)
        assertEquals("callback", keeper.says(70_000)!!["via"])
        // An answer older than the kept one changes nothing.
        keeper.told(true, true, 65_000, unitB)
        assertEquals("9c:53:22:0a:1b:2c", keeper.says(70_000)!!["id"])
    }

    @Test
    fun `below Android 11 it is unsupported and nothing is asked`() {
        for (sdk in 28..29) {
            val keeper = WifiPlaceKeeper(sdk)
            var asked = false
            keeper.read(true, true, 1_000) { asked = true; unitA }
            keeper.told(true, true, 1_000, unitA)
            assertEquals(false, asked)
            val said = keeper.report(9_000, grant = null, canGrant = null, locOn = true)!!
            assertEquals(listOf<Any?>("unsupported", null, null, 0L), listOf(said["state"], said["via"], said["id"], said["age"]))
            assertNull(said["grant"])
        }
    }
}
