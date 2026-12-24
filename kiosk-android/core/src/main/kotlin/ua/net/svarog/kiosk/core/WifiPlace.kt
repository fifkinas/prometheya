package ua.net.svarog.kiosk.core

/**
 * «Т-17a» (P-234 D1) -- which Wi-Fi access point the tablet is joined to, so the
 * site can say near which one a table stands. The pure part: the shape of an id,
 * Android's placeholder, the four states, the two ways, the age. The calls to
 * Android live in the app module (`AccessPoint.kt`).
 *
 * Android gives the id only to an app that holds the location permission, with
 * the tablet's location switched on and the app in front of a lit screen. The
 * shell holds the permission for this id alone and asks no location service for
 * anything (`NoLocationServiceTest`).
 */
object WifiPlace {
    /** Below Android 11 nothing of this runs: no permission is asked and no id is read. */
    const val SINCE_SDK = 30

    /** What Android answers in place of an id it does not want to give. */
    const val PLACEHOLDER = "02:00:00:00:00:00"
    private const val NO_POINT = "00:00:00:00:00:00"
    private val SHAPE = Regex("^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")

    enum class State(val word: String) {
        /** A read made in front gave an id. */
        OK("ok"),

        /** A read made in front gave the placeholder, or Android refused it. */
        REFUSED("refused"),

        /** The tablet is not on Wi-Fi. */
        NO_WIFI("no_wifi"),

        /** Android below 11. */
        UNSUPPORTED("unsupported"),
    }

    /** The two ways the shell learns it; the bench asks which of them sees a move between units. */
    enum class Via(val word: String) {
        /** Android's own notice of a changed network (Android 12+). */
        CALLBACK("callback"),

        /** The shell's question at every `info` and every request of its own. */
        READ("read"),
    }

    /** One answer of Android's, as it came. [joined]: the tablet is on a Wi-Fi network now. */
    data class Raw(val joined: Boolean, val bssid: String?, val rssi: Int?, val freq: Int?) {
        companion object {
            val NOT_JOINED = Raw(joined = false, bssid = null, rssi = null, freq = null)
        }
    }

    /** One reading with the moment it was read, on the boot clock (`elapsedRealtime`). */
    data class Reading(
        val state: State,
        val via: Via?,
        val id: String?,
        val rssi: Int?,
        val freq: Int?,
        val atMs: Long,
    )

    /** An access point's id in lower case, or null: another shape, the placeholder, or no point at all. */
    fun id(raw: String?): String? =
        raw?.trim()?.lowercase()?.takeIf { SHAPE.matches(it) && it != PLACEHOLDER && it != NO_POINT }

    /**
     * [raw] is null when Android refused the read. «Not on Wi-Fi» is decided by the
     * connection and never by the id: Android hides the id of a tablet with no
     * network behind the same placeholder.
     */
    fun judge(raw: Raw?, via: Via, atMs: Long): Reading {
        fun without(state: State) = Reading(state, via, null, null, null, atMs)
        if (raw == null) return without(State.REFUSED)
        if (!raw.joined || raw.bssid == null || raw.bssid.trim() == NO_POINT) return without(State.NO_WIFI)
        val id = id(raw.bssid) ?: return without(State.REFUSED)
        // Android's «unknown» signal is -127 and its «unknown» frequency -1.
        return Reading(State.OK, via, id, raw.rssi?.takeIf { it in -120..0 }, raw.freq?.takeIf { it > 0 }, atMs)
    }
}

/**
 * Keeps the newest reading of the two ways, and holds the one gate (A4): the
 * screen is lit AND the shell's activity is in front. Outside it there is no read
 * at all -- Android refuses the id then, and a refusal would wipe the place the
 * tablet is known to stand at -- so the kept reading goes out with its growing
 * age, whoever asked: a start, a mark, a screen boundary, the tick, `info`.
 */
class WifiPlaceKeeper(private val sdk: Int) {
    private var kept: WifiPlace.Reading? = null

    private fun open(interactive: Boolean, resumed: Boolean) =
        interactive && resumed && sdk >= WifiPlace.SINCE_SDK

    /** The question: [ask] is called only inside the gate; null from it is Android's refusal. */
    fun read(interactive: Boolean, resumed: Boolean, nowMs: Long, ask: () -> WifiPlace.Raw?) {
        if (open(interactive, resumed)) keep(WifiPlace.judge(ask(), WifiPlace.Via.READ, nowMs))
    }

    /** Android's notice; one that comes outside the gate is dropped. */
    fun told(interactive: Boolean, resumed: Boolean, nowMs: Long, raw: WifiPlace.Raw) {
        if (open(interactive, resumed)) keep(WifiPlace.judge(raw, WifiPlace.Via.CALLBACK, nowMs))
    }

    private fun keep(new: WifiPlace.Reading) {
        val old = kept
        if (old == null) {
            kept = new
            return
        }
        if (new.atMs < old.atMs) return
        // One refusal does not wipe an id read a moment ago (A3).
        val fresh = new.atMs - old.atMs < FRESH_MS
        if (new.state == WifiPlace.State.REFUSED && old.state == WifiPlace.State.OK && fresh) return
        // The question comes with every beat, so it would always be the newer one and the
        // notice would never be seen: `via` names the way that saw this answer first.
        val same = new.state == old.state && new.id == old.id
        kept = if (same) new.copy(via = old.via) else new
    }

    /**
     * The `ap` object, the same on both roads (the bridge's `info` and the shell's
     * own request). Null until the first reading made inside the gate (A6): there is
     * nothing to say yet, and an invented state would be a lie.
     *
     * [grant] is the location permission as held now, [locOn] the tablet's location
     * switch; null where the shell cannot tell.
     */
    fun report(nowMs: Long, grant: Boolean?, canGrant: Boolean?, locOn: Boolean?): Map<String, Any?>? {
        val reading = if (sdk < WifiPlace.SINCE_SDK) {
            WifiPlace.Reading(WifiPlace.State.UNSUPPORTED, null, null, null, null, nowMs)
        } else {
            kept ?: return null
        }
        return linkedMapOf(
            "state" to reading.state.word,
            "via" to reading.via?.word,
            "id" to reading.id,
            "rssi" to reading.rssi,
            "freq" to reading.freq,
            "age" to ((nowMs - reading.atMs) / 1000).coerceAtLeast(0),
            "grant" to grant,
            "can_grant" to canGrant,
            "loc_on" to locOn,
        )
    }

    companion object {
        /** How long an id outlives a refusal: the server's own limit for a reading it learns from. */
        const val FRESH_MS = 90_000L
    }
}
