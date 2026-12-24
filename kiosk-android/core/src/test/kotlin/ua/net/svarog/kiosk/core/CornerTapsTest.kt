package ua.net.svarog.kiosk.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The door to the service PIN over any page: seven taps, one corner, three seconds. */
class CornerTapsTest {
    private val corner = 100f

    /** The number of the tap that opened the door, or null. */
    private fun opensAt(taps: CornerTaps, times: List<Long>, x: Float = 40f, y: Float = 40f): Int? =
        times.indexOfFirst { taps.tap(x, y, it) }.takeIf { it >= 0 }?.plus(1)

    @Test
    fun `the seventh quick tap in the corner opens it`() {
        assertEquals(7, opensAt(CornerTaps(corner), List(7) { 1_000L + it * 300 }))
    }

    @Test
    fun `seven taps in exactly three seconds still count`() {
        assertEquals(7, opensAt(CornerTaps(corner), List(7) { it * 500L }))
    }

    @Test
    fun `six taps open nothing`() {
        assertEquals(null, opensAt(CornerTaps(corner), List(6) { it * 100L }))
    }

    @Test
    fun `taps too far apart open nothing, however many`() {
        assertEquals(null, opensAt(CornerTaps(corner), List(40) { it * 501L }))
    }

    @Test
    fun `a pause does not lend its old taps to a new try`() {
        val taps = CornerTaps(corner)
        assertEquals(null, opensAt(taps, List(6) { it * 100L }))
        assertEquals(null, opensAt(taps, List(6) { 60_000L + it * 100 }))
        assertTrue(taps.tap(40f, 40f, 60_700))
    }

    @Test
    fun `taps outside the corner open nothing`() {
        for ((x, y) in listOf(101f to 40f, 40f to 101f, 1_200f to 700f, -1f to 40f, 40f to -1f)) {
            assertEquals(null, opensAt(CornerTaps(corner), List(20) { it * 50L }, x, y), "$x, $y")
        }
        assertEquals(7, opensAt(CornerTaps(corner), List(7) { it * 50L }, 0f, corner), "its edges belong to it")
    }

    @Test
    fun `one tap elsewhere starts the count again`() {
        val taps = CornerTaps(corner)
        assertEquals(null, opensAt(taps, List(6) { it * 100L }))
        assertFalse(taps.tap(600f, 400f, 650))
        assertEquals(7, opensAt(taps, List(7) { 700L + it * 100 }))
    }

    @Test
    fun `an open door starts from nothing`() {
        val taps = CornerTaps(corner)
        assertEquals(7, opensAt(taps, List(7) { it * 100L }))
        assertEquals(null, opensAt(taps, List(6) { 700L + it * 100 }))
    }
}
