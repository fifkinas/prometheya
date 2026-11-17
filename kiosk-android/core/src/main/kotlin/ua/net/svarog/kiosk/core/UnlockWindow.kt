package ua.net.svarog.kiosk.core

/**
 * An open door (P-144 D9), timed on the clock nobody can set: `elapsedRealtime`,
 * the milliseconds since boot. A wall-clock deadline moved with the date -- set the
 * date back a day inside the window and the relock came a day late. A deadline from
 * an earlier boot means nothing, so the window also names the boot it was opened in,
 * and one that claims more than [MAX_MS] ahead is closed whatever it says.
 */
data class UnlockWindow(val kind: Kind, val deadlineElapsedMs: Long, val boot: Int) {
    enum class Kind {
        NONE,

        /**
         * Door 1, from the site (`open_tablet`, fetched by the shell itself): the
         * lock task and the status bar open. The offline door (P-154 D1.1) opens
         * the shell's own Wi-Fi card inside the lock task, so it needs no window.
         */
        SITE,
    }

    fun isOpen(nowElapsedMs: Long, currentBoot: Int): Boolean =
        kind != Kind.NONE && boot == currentBoot && nowElapsedMs < deadlineElapsedMs &&
            deadlineElapsedMs - nowElapsedMs <= MAX_MS

    fun remainingMs(nowElapsedMs: Long, currentBoot: Int): Long =
        if (isOpen(nowElapsedMs, currentBoot)) deadlineElapsedMs - nowElapsedMs else 0

    /** Recorded as open but past its time or from another boot: the shell must relock. */
    fun isStale(nowElapsedMs: Long, currentBoot: Int): Boolean =
        kind != Kind.NONE && !isOpen(nowElapsedMs, currentBoot)

    companion object {
        const val MAX_MINUTES = 10L
        const val MAX_MS = MAX_MINUTES * 60_000

        val CLOSED = UnlockWindow(Kind.NONE, 0, 0)

        fun open(kind: Kind, minutes: Long, nowElapsedMs: Long, boot: Int): UnlockWindow {
            require(kind != Kind.NONE) { "a window opens a door" }
            return UnlockWindow(kind, nowElapsedMs + minutes.coerceIn(1, MAX_MINUTES) * 60_000, boot)
        }
    }
}
