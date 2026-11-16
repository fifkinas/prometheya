package ua.net.svarog.kiosk.core

/**
 * A refused update waits before the next try (P-144 D8). Without it a stale
 * sha256 in the server's offer made every tablet download the APK on every beat
 * and throw it away, and an install Android refused was committed again each
 * minute. The wait belongs to one offer -- `(version_code, sha256)` -- starts at
 * an hour and doubles, to [MAX_MS]; a download failure and an install failure
 * count alike. A new offer starts clean.
 */
data class UpdateBackoff(val versionCode: Long, val sha256: String, val failures: Int, val nextTryMs: Long) {
    fun appliesTo(offer: ShellOffer): Boolean = offer.versionCode == versionCode && offer.sha256 == sha256

    fun mayTry(offer: ShellOffer, nowMs: Long): Boolean = !appliesTo(offer) || nowMs >= nextTryMs

    companion object {
        const val FIRST_MS = 60 * 60_000L
        private const val MAX_DOUBLINGS = 5

        /** 1 h doubled five times: no offer waits longer than 32 hours. */
        const val MAX_MS = FIRST_MS shl MAX_DOUBLINGS

        fun waitMs(failures: Int): Long = FIRST_MS shl (failures - 1).coerceIn(0, MAX_DOUBLINGS)

        fun after(previous: UpdateBackoff?, offer: ShellOffer, nowMs: Long): UpdateBackoff {
            val failures = if (previous != null && previous.appliesTo(offer)) previous.failures + 1 else 1
            return UpdateBackoff(offer.versionCode, offer.sha256, failures, nowMs + waitMs(failures))
        }
    }
}
