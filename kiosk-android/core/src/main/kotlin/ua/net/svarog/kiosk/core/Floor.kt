package ua.net.svarog.kiosk.core

import kotlin.math.abs

/**
 * The least time between two acts of one kind (P-154 D2.5). A script injected
 * into the station page can still ask for a reboot or a USB pulse; the floor is
 * what bounds it. A clock that moved more than the interval since the last act
 * (forwards or back) lets the next one through -- the act itself sets a new mark.
 */
class Floor(val intervalMs: Long) {
    /** [lastMs] ≤ 0 means «never». */
    fun allows(lastMs: Long, nowMs: Long): Boolean = lastMs <= 0 || abs(nowMs - lastMs) >= intervalMs
}

object Floors {
    /** A reboot ordered by the page, on the wall clock, kept across the reboot it caused. */
    val PAGE_REBOOT = Floor(10 * 60_000L)

    /** `usbPulse`, on the boot clock. */
    val USB_PULSE = Floor(60_000L)

    /** A new `shell_mark` from the page makes the shell ask its orders, not oftener than this. */
    val MARK_ASK = Floor(20_000L)
}
