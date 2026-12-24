package ua.net.svarog.kiosk.core

/**
 * P-154 D1.1 -- the shell's own Wi-Fi card, behind the service PIN on the
 * «Немає зв'язку» card. It replaces Android's Settings panel: the card is ours
 * and inside the lock task, so nothing of the tablet but «join this network» is
 * within reach of the person who holds the PIN.
 *
 * «Підключити» adds the network as WPA2-PSK and enables it; it never removes a
 * network the tablet already knows, so if the new one fails and the old one
 * comes back the tablet goes back by itself. One exception: Android keys a saved
 * network by its name, so the plant's own name typed with a wrong password
 * overwrites the working entry -- the right password typed again repairs it.
 * Success is not read from Wi-Fi at
 * all: the offline card's own retry loads the station page, and the page closes
 * every card. This is the pure part -- the form's rule and the result lines.
 */
object WifiCard {
    const val CONNECT_TIMEOUT_MS = 30_000L

    /** The card closes by itself after so long without a touch, so nobody finds it open behind the PIN. */
    const val IDLE_MS = 120_000L

    /** `addNetwork` gave no id (below Android 12, which has no status code to name). */
    const val ADD_REFUSED = -1

    /** The network was added but `enableNetwork` refused it. */
    const val ENABLE_REFUSED = -2

    private const val SSID_MAX_BYTES = 32
    private val HEX64 = Regex("^[0-9A-Fa-f]{64}$")

    sealed class State {
        /** The form with no result line. */
        object Form : State()

        /** The `wifi_connecting` line, until the page returns or [untilMs] passes. */
        data class Connecting(val ssid: String, val untilMs: Long) : State()

        /** The `wifi_timed_out` line: thirty seconds passed without the page. */
        data class TimedOut(val ssid: String) : State()

        /** The `wifi_rejected` line, with Android's refusal code. */
        data class Rejected(val ssid: String, val code: Int) : State()
    }

    /**
     * An SSID is 1–32 bytes; a WPA2 passphrase is 8–63 printable ASCII characters,
     * or the 64-hex key itself. «Підключити» stays disabled until both hold, so a
     * typo never reaches Android as a «code -1» nobody on the floor can read.
     */
    fun canConnect(ssid: String, password: String): Boolean =
        ssid.isNotBlank() && ssid.toByteArray(Charsets.UTF_8).size <= SSID_MAX_BYTES && passwordValid(password)

    fun passwordValid(password: String): Boolean =
        HEX64.matches(password) || (password.length in 8..63 && password.all { it in ' '..'~' })

    fun connectEnabled(state: State, ssid: String, password: String): Boolean =
        state !is State.Connecting && canConnect(ssid, password)

    /** The press of «Підключити»: null when the form may not connect now. */
    fun connect(state: State, ssid: String, password: String, nowMs: Long): State.Connecting? =
        if (connectEnabled(state, ssid, password)) State.Connecting(ssid, nowMs + CONNECT_TIMEOUT_MS) else null

    /** Android's answer to the add and the enable: null is «accepted», a number is its refusal. */
    fun added(state: State, refusal: Int?): State =
        if (state is State.Connecting && refusal != null) State.Rejected(state.ssid, refusal) else state

    /** The clock: thirty seconds without the page back is the timed-out line. */
    fun tick(state: State, nowMs: Long): State =
        if (state is State.Connecting && nowMs >= state.untilMs) State.TimedOut(state.ssid) else state

    /** `WifiConfiguration.SSID`: the name in double quotes, as Android wants a UTF-8 name. */
    fun ssidLiteral(ssid: String): String = "\"" + ssid + "\""

    /** `WifiConfiguration.preSharedKey`: a passphrase in quotes, the 64-hex key bare. */
    fun pskLiteral(password: String): String =
        if (HEX64.matches(password)) password.lowercase() else "\"" + password + "\""
}
