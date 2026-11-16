package ua.net.svarog.kiosk.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class DoorTimingTest {
    private val boot = 41
    private val now = 7_200_000L

    @Test
    fun `a window is open until its deadline on the boot clock`() {
        val w = UnlockWindow.open(UnlockWindow.Kind.SITE, 10, now, boot)
        assertEquals(now + 600_000, w.deadlineElapsedMs)
        assertTrue(w.isOpen(now, boot))
        assertEquals(1L, w.remainingMs(now + 599_999, boot))
        assertFalse(w.isOpen(now + 600_000, boot))
        assertTrue(w.isStale(now + 600_000, boot))
        assertEquals(0L, w.remainingMs(now + 600_000, boot))
    }

    @Test
    fun `the minutes are held to one through ten`() {
        assertEquals(now + 60_000, UnlockWindow.open(UnlockWindow.Kind.WIFI, 0, now, boot).deadlineElapsedMs)
        assertEquals(now + 600_000, UnlockWindow.open(UnlockWindow.Kind.WIFI, 30, now, boot).deadlineElapsedMs)
        assertFailsWith<IllegalArgumentException> { UnlockWindow.open(UnlockWindow.Kind.NONE, 5, now, boot) }
    }

    @Test
    fun `a window from another boot is closed and must relock`() {
        val w = UnlockWindow.open(UnlockWindow.Kind.SITE, 10, now, boot)
        // After a reboot the boot clock starts again near zero, so the old deadline lies ahead.
        assertFalse(w.isOpen(30_000, boot + 1))
        assertTrue(w.isStale(30_000, boot + 1))
    }

    @Test
    fun `a deadline more than ten minutes ahead is closed whatever it says`() {
        // A reboot the boot count did not see: the clock restarted below the window's start.
        val w = UnlockWindow.open(UnlockWindow.Kind.SITE, 10, now, boot)
        assertFalse(w.isOpen(now - 1, boot))
        assertTrue(w.isStale(now - 1, boot))
    }

    @Test
    fun `no door is never open and never stale`() {
        assertFalse(UnlockWindow.CLOSED.isOpen(0, 0))
        assertFalse(UnlockWindow.CLOSED.isStale(now, boot))
    }

    private val offer = ShellOffer(7, "a".repeat(64), ShellOffer.DEFAULT_PATH)

    @Test
    fun `a refused update waits an hour, then two, then four`() {
        val t = 1_000_000L
        val first = UpdateBackoff.after(null, offer, t)
        assertEquals(t + 3_600_000, first.nextTryMs)
        assertFalse(first.mayTry(offer, t + 3_599_999))
        assertTrue(first.mayTry(offer, t + 3_600_000))
        val second = UpdateBackoff.after(first, offer, t)
        assertEquals(t + 7_200_000, second.nextTryMs)
        assertEquals(t + 14_400_000, UpdateBackoff.after(second, offer, t).nextTryMs)
    }

    @Test
    fun `the wait stops at thirty-two hours`() {
        assertEquals(UpdateBackoff.MAX_MS, UpdateBackoff.waitMs(6))
        assertEquals(UpdateBackoff.MAX_MS, UpdateBackoff.waitMs(60))
        assertEquals(32 * 3_600_000L, UpdateBackoff.MAX_MS)
    }

    @Test
    fun `a new offer starts clean and is not held by the old one's wait`() {
        val t = 1_000_000L
        val held = UpdateBackoff.after(UpdateBackoff.after(null, offer, t), offer, t)
        val fixed = offer.copy(sha256 = "b".repeat(64))
        assertTrue(held.mayTry(fixed, t))
        assertEquals(1, UpdateBackoff.after(held, fixed, t).failures)
        assertTrue(held.mayTry(offer.copy(versionCode = 8), t))
    }
}
