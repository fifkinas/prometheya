package ua.net.svarog.kiosk.core

import java.time.Duration
import java.time.Instant
import java.time.LocalTime
import java.time.ZonedDateTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The table of moments P-145 «Brief 3K» names; the server's `target()` keeps the same one. */
class ScreenClockTest {
    private fun kyiv(y: Int, m: Int, d: Int, h: Int, mi: Int, s: Int = 0): Instant =
        ZonedDateTime.of(y, m, d, h, mi, s, 0, KYIV).toInstant()

    /** A plan whose server answer has expired, so the schedule alone decides. */
    private fun schedule(weekdays: Int = 63, bySchedule: Boolean = true) = ScreenPlan(
        want = true,
        until = Instant.EPOCH,
        bySchedule = bySchedule,
        onAt = LocalTime.of(7, 0),
        offAt = LocalTime.of(19, 0),
        weekdays = weekdays,
        skew = Duration.ZERO,
    )

    private fun at(plan: ScreenPlan?, now: Instant) = ScreenClock.target(plan, now)

    @Test
    fun `no plan yet keeps the screen on`() {
        assertEquals(ScreenTarget(true, null), at(null, kyiv(2026, 11, 16, 3, 0)))
    }

    @Test
    fun `the boundary minute belongs to the new state`() {
        // 16.11.2026 is a Monday.
        val p = schedule()
        assertEquals(ScreenTarget(false, kyiv(2026, 11, 16, 7, 0)), at(p, kyiv(2026, 11, 16, 6, 59, 59)))
        assertEquals(ScreenTarget(true, kyiv(2026, 11, 16, 19, 0)), at(p, kyiv(2026, 11, 16, 7, 0)))
        assertEquals(ScreenTarget(true, kyiv(2026, 11, 16, 19, 0)), at(p, kyiv(2026, 11, 16, 18, 59, 59)))
        assertEquals(ScreenTarget(false, kyiv(2026, 11, 17, 7, 0)), at(p, kyiv(2026, 11, 16, 19, 0)))
    }

    @Test
    fun `saturday evening is dark until monday morning`() {
        val p = schedule()
        val monday = kyiv(2026, 11, 23, 7, 0)
        assertEquals(ScreenTarget(false, monday), at(p, kyiv(2026, 11, 21, 19, 0)))
        assertEquals(ScreenTarget(false, monday), at(p, kyiv(2026, 11, 22, 12, 0)))
        assertEquals(ScreenTarget(true, kyiv(2026, 11, 21, 19, 0)), at(p, kyiv(2026, 11, 21, 10, 0)))
    }

    @Test
    fun `an override that ends in dark hours hands over to the schedule`() {
        val p = schedule().copy(want = true, until = kyiv(2026, 11, 16, 21, 10))
        assertEquals(ScreenTarget(true, kyiv(2026, 11, 16, 21, 10)), at(p, kyiv(2026, 11, 16, 21, 0)))
        assertEquals(ScreenTarget(false, kyiv(2026, 11, 17, 7, 0)), at(p, kyiv(2026, 11, 16, 21, 10)))
    }

    @Test
    fun `a manual off inside working hours holds until its end`() {
        val p = schedule().copy(want = false, until = kyiv(2026, 11, 17, 7, 0))
        assertEquals(ScreenTarget(false, kyiv(2026, 11, 17, 7, 0)), at(p, kyiv(2026, 11, 16, 15, 0)))
    }

    @Test
    fun `an off with no end holds until the next plan`() {
        val p = schedule().copy(want = false, until = null)
        assertEquals(ScreenTarget(false, null), at(p, kyiv(2026, 11, 16, 12, 0)))
    }

    @Test
    fun `spring forward 2027 - monday 07 00 is 04 00 UTC`() {
        val p = schedule()
        val target = at(p, kyiv(2027, 3, 27, 19, 0))
        assertEquals(false, target.want)
        assertEquals(Instant.parse("2027-03-29T04:00:00Z"), target.until)
        assertEquals(Instant.parse("2027-03-27T17:00:00Z"), kyiv(2027, 3, 27, 19, 0))
    }

    @Test
    fun `fall back 2027 - monday 07 00 is 05 00 UTC`() {
        val p = schedule()
        val target = at(p, kyiv(2027, 10, 30, 19, 0))
        assertEquals(false, target.want)
        assertEquals(Instant.parse("2027-11-01T05:00:00Z"), target.until)
        assertEquals(Instant.parse("2027-10-30T16:00:00Z"), kyiv(2027, 10, 30, 19, 0))
    }

    @Test
    fun `every day on the clock-change sundays themselves`() {
        val p = schedule(weekdays = 127)
        assertEquals(
            ScreenTarget(false, Instant.parse("2027-03-28T04:00:00Z")),
            at(p, Instant.parse("2027-03-28T03:30:00Z")),
        )
        assertEquals(
            ScreenTarget(true, Instant.parse("2027-03-28T16:00:00Z")),
            at(p, Instant.parse("2027-03-28T04:00:00Z")),
        )
        assertEquals(
            ScreenTarget(true, Instant.parse("2027-10-31T17:00:00Z")),
            at(p, Instant.parse("2027-10-31T05:00:00Z")),
        )
    }

    @Test
    fun `schedule off means on, no days means off`() {
        assertEquals(ScreenTarget(true, null), at(schedule(bySchedule = false), kyiv(2026, 11, 22, 3, 0)))
        assertEquals(ScreenTarget(false, null), at(schedule(weekdays = 0), kyiv(2026, 11, 16, 12, 0)))
    }

    @Test
    fun `the alarm is set on the device clock when the server runs ahead`() {
        val received = kyiv(2026, 11, 16, 6, 0)
        val plan = ScreenPlan.decode(
            mapOf(
                "want" to "off",
                "until" to "2026-11-16T07:00:00+02:00",
                "on_at" to "07:00",
                "off_at" to "19:00",
                "weekdays" to 63L,
                "server_now" to "2026-11-16T06:01:00+02:00",
            ),
            received,
        )
        assertNotNull(plan)
        assertEquals(Duration.ofMinutes(1), plan.skew)
        assertEquals(ScreenTarget(false, kyiv(2026, 11, 16, 6, 59)), at(plan, received))
        // At 06:59 device time it is 07:00 on the server: on until 19:00 server = 18:59 device.
        assertEquals(ScreenTarget(true, kyiv(2026, 11, 16, 18, 59)), at(plan, kyiv(2026, 11, 16, 6, 59)))
    }

    @Test
    fun `a scan lights a dark screen for thirty minutes`() {
        val dark = ScreenTarget(false, kyiv(2026, 11, 17, 7, 0))
        val scan = kyiv(2026, 11, 16, 20, 0)
        assertEquals(
            ScreenTarget(true, kyiv(2026, 11, 16, 20, 30)),
            ScreenClock.effective(dark, scan, kyiv(2026, 11, 16, 20, 10)),
        )
        assertEquals(dark, ScreenClock.effective(dark, scan, kyiv(2026, 11, 16, 20, 30)))
        val lit = ScreenTarget(true, kyiv(2026, 11, 16, 19, 0))
        assertEquals(lit, ScreenClock.effective(lit, scan, kyiv(2026, 11, 16, 12, 0)))
    }

    @Test
    fun `the screen the shell lit itself is not a person at the table`() {
        // No wake of its own this boot: every SCREEN_ON is a person.
        assertFalse(ScreenClock.isOwnWake(0, 5_000))
        // The echo of the shell's own wake, inside the wake lock's ten seconds.
        assertTrue(ScreenClock.isOwnWake(100_000, 100_000))
        assertTrue(ScreenClock.isOwnWake(100_000, 109_999))
        // After them, or from a clock that ran backwards: a person.
        assertFalse(ScreenClock.isOwnWake(100_000, 110_000))
        assertFalse(ScreenClock.isOwnWake(100_000, 99_999))
    }

    @Test
    fun `a wake that runs into the morning ends at the morning boundary`() {
        val dark = ScreenTarget(false, kyiv(2026, 11, 17, 7, 0))
        val scan = kyiv(2026, 11, 17, 6, 50)
        assertEquals(
            ScreenTarget(true, kyiv(2026, 11, 17, 7, 0)),
            ScreenClock.effective(dark, scan, kyiv(2026, 11, 17, 6, 55)),
        )
    }

    @Test
    fun `a plan the shell cannot carry out is refused`() {
        val now = Instant.parse("2026-11-16T10:00:00Z")
        assertNull(ScreenPlan.decode(mapOf("want" to "maybe"), now))
        assertNull(ScreenPlan.decode(mapOf("want" to "on", "on_at" to "19:00", "off_at" to "07:00"), now))
        assertNull(ScreenPlan.decode(mapOf("want" to "on", "weekdays" to 300L), now))
        assertNull(ScreenPlan.decode(mapOf("want" to "on", "until" to "tomorrow"), now))
        val ok = ScreenPlan.decode(mapOf("want" to "on"), now)
        assertNotNull(ok)
        assertEquals(63, ok.weekdays)
        assertEquals(LocalTime.of(7, 0), ok.onAt)
    }
}
