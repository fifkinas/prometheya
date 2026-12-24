package ua.net.svarog.kiosk.core

/**
 * The way to the service PIN over any page: [TAPS] quick taps in the top left corner,
 * [CORNER_DP] on a side, within [WITHIN_MS]. The «Немає зв'язку» card alone was no way
 * to it: once the page has been loaded, the site's service worker answers `/station`
 * from its cache, so without a server the load does not fail and the card never comes.
 *
 * A tap anywhere else starts the count again. Nothing on the screen names the corner:
 * a button there would be pressed all day.
 */
class CornerTaps(private val cornerPx: Float) {
    private val times = ArrayDeque<Long>()

    /** One finger down at [x], [y] of the window at [atMs] of one clock; true for the tap that opens the door. */
    fun tap(x: Float, y: Float, atMs: Long): Boolean {
        if (x !in 0f..cornerPx || y !in 0f..cornerPx) {
            times.clear()
            return false
        }
        times.addLast(atMs)
        while (atMs - times.first() > WITHIN_MS) times.removeFirst()
        if (times.size < TAPS) return false
        times.clear()
        return true
    }

    companion object {
        const val TAPS = 7
        const val WITHIN_MS = 3_000L
        const val CORNER_DP = 96
    }
}
