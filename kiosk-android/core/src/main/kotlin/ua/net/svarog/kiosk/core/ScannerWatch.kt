package ua.net.svarog.kiosk.core

/**
 * What Android says about one input device -- the fields of `InputDevice` the
 * scanner test reads, copied out so the test runs without Android (P-150 D1).
 */
data class InputFacts(
    val id: Int,
    val name: String,
    /** `InputDevice.isExternal()`; null before API 29, where it does not exist. */
    val external: Boolean?,
    val virtual: Boolean,
    val vendorId: Int,
    val productId: Int,
    val keyboardSource: Boolean,
    val alphabetic: Boolean,
) {
    val pair: String get() = "%04x:%04x".format(vendorId and 0xFFFF, productId and 0xFFFF)
}

/**
 * Is this device «the scanner»? An external keyboard that types text: the wedge
 * over the hub, and equally a Bluetooth scanner (`docs/scanners.md`'s fallback).
 * Android hides it from `UsbManager` (a boot keyboard is deny-listed there), so
 * the input layer is the only place it can be seen at all.
 *
 * On API 28 `isExternal()` is missing: a device that is not virtual and names a
 * vendor stands in for it. A hub that shows up as a keyboard itself is excluded
 * by its `vvvv:pppp` in the plan's `usb.ignore`.
 */
fun isScanner(device: InputFacts, ignore: Set<String>): Boolean {
    if (device.virtual || !device.keyboardSource || !device.alphabetic) return false
    val external = device.external ?: (device.vendorId != 0)
    if (!external) return false
    return device.pair !in ignore
}

/** What `info.scanner` carries (P-150 D2). */
data class ScannerReport(
    val present: Boolean,
    /** «Name vvvv:pppp» of a scanner present now, else of the last one seen. */
    val name: String?,
    val lostAtMs: Long?,
    val returnedAtMs: Long?,
    /** Since the previous read. */
    val losses: Int,
    /** Since the previous read. */
    val absentMs: Long,
)

/**
 * The scanner's presence over time. The Android side feeds it the input
 * listener's added / changed / removed; the page's `info` reads it once a
 * minute, and every read takes the two counters (losses and the milliseconds
 * without a scanner) and starts them again -- a beat that does not reach the
 * server is the page's to hand on, as it does with the wedge bursts.
 *
 * Not thread-safe: the shell calls it on its main thread only.
 */
class ScannerWatch(startMs: Long, initial: List<InputFacts> = emptyList(), ignore: Set<String> = emptySet()) {
    private val devices = LinkedHashMap<Int, InputFacts>()
    private var ignore: Set<String> = ignore.map { it.lowercase() }.toSet()
    private var present = false
    private var lastName: String? = null
    private var lostAtMs: Long? = null
    private var returnedAtMs: Long? = null
    private var losses = 0
    private var absentAccumMs = 0L
    private var absentMarkMs: Long? = null

    init {
        initial.forEach { devices[it.id] = it }
        present = scanners().isNotEmpty()
        lastName = scanners().firstOrNull()?.label()
        // Absent at start: the time counts, a loss does not -- nothing was lost.
        if (!present) absentMarkMs = startMs
    }

    /** A presence change the shell pushes to the page as `{event: 'scanner', present, at}`. */
    data class Change(val present: Boolean, val atMs: Long)

    fun added(device: InputFacts, nowMs: Long): Change? {
        devices[device.id] = device
        return settle(nowMs)
    }

    fun changed(device: InputFacts, nowMs: Long): Change? = added(device, nowMs)

    fun removed(id: Int, nowMs: Long): Change? {
        devices.remove(id)
        return settle(nowMs)
    }

    fun setIgnore(pairs: Set<String>, nowMs: Long): Change? {
        ignore = pairs.map { it.lowercase() }.toSet()
        return settle(nowMs)
    }

    fun peek(nowMs: Long): ScannerReport = report(nowMs)

    /** The report with its counters, which start again from this moment. */
    fun read(nowMs: Long): ScannerReport {
        val r = report(nowMs)
        losses = 0
        absentAccumMs = 0
        if (absentMarkMs != null) absentMarkMs = nowMs
        return r
    }

    private fun report(nowMs: Long): ScannerReport = ScannerReport(
        present = present,
        name = lastName,
        lostAtMs = lostAtMs,
        returnedAtMs = returnedAtMs,
        losses = losses,
        absentMs = absentAccumMs + (absentMarkMs?.let { (nowMs - it).coerceAtLeast(0) } ?: 0),
    )

    private fun scanners(): List<InputFacts> = devices.values.filter { isScanner(it, ignore) }

    private fun InputFacts.label(): String = "${name.take(80)} $pair"

    private fun settle(nowMs: Long): Change? {
        val found = scanners()
        found.firstOrNull()?.let { lastName = it.label() }
        val now = found.isNotEmpty()
        if (now == present) return null
        present = now
        if (now) {
            returnedAtMs = nowMs
            absentMarkMs?.let { absentAccumMs += (nowMs - it).coerceAtLeast(0) }
            absentMarkMs = null
        } else {
            lostAtMs = nowMs
            losses += 1
            absentMarkMs = nowMs
        }
        return Change(now, nowMs)
    }
}
