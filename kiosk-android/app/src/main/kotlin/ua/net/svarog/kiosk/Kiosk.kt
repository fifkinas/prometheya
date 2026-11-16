package ua.net.svarog.kiosk

import android.content.Context
import android.content.SharedPreferences
import android.hardware.input.InputManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.view.InputDevice
import java.lang.ref.WeakReference
import java.security.SecureRandom
import java.time.Instant
import ua.net.svarog.kiosk.core.InputFacts
import ua.net.svarog.kiosk.core.Json
import ua.net.svarog.kiosk.core.PinDoorState
import ua.net.svarog.kiosk.core.PinRecord
import ua.net.svarog.kiosk.core.ScannerWatch
import ua.net.svarog.kiosk.core.ScreenPlan
import ua.net.svarog.kiosk.core.ShellOffer
import ua.net.svarog.kiosk.core.Origin

/**
 * The shell's process-wide state: the origin, the kept settings, the scanner
 * watch and a weak handle on the one activity. Everything here is touched on
 * the main thread only.
 */
object Kiosk {
    lateinit var app: Context
        private set
    lateinit var origin: Origin
        private set
    lateinit var store: Store
        private set
    lateinit var scanner: ScannerWatch
        private set

    private var started = false
    private var activityRef: WeakReference<KioskActivity>? = null
    val main = Handler(Looper.getMainLooper())

    /** What the page last said in `alive` (P-144 D7, D8). */
    var lastAliveMs: Long = 0
    var seated: Boolean? = null

    /** The last scan or touch, in memory; written to the store at most twice a minute. */
    var lastActivityMs: Long = 0
        private set
    private var lastActivitySavedMs = 0L

    /** The screen state the shell last applied, so a key on a lit screen costs nothing. */
    var screenWanted: Boolean = true

    var activity: KioskActivity?
        get() = activityRef?.get()
        set(value) {
            activityRef = value?.let { WeakReference(it) }
        }

    val startUrl: String get() = origin.resolve("/station")

    fun init(context: Context) {
        if (started) return
        app = context.applicationContext
        origin = Origin.parse(BuildConfig.ORIGIN)
        store = Store(app)
        lastActivityMs = store.lastActivityMs
        startScannerWatch()
        started = true
    }

    fun noteActivity(nowMs: Long = System.currentTimeMillis()) {
        lastActivityMs = nowMs
        if (nowMs - lastActivitySavedMs > 30_000) {
            lastActivitySavedMs = nowMs
            store.lastActivityMs = nowMs
        }
        // A scan or a touch on a screen the plan wants dark lights it for half an hour.
        if (!screenWanted) ScreenController.evaluate(app)
    }

    val unlocked: Boolean get() = System.currentTimeMillis() < store.unlockedUntilMs

    // -- the scanner (P-150 D1) ------------------------------------------------

    private fun startScannerWatch() {
        val input = app.getSystemService(InputManager::class.java)
        val now = System.currentTimeMillis()
        val initial = input.inputDeviceIds.toList().mapNotNull { id -> input.getInputDevice(id)?.let { facts(it) } }
        scanner = ScannerWatch(now, initial, store.usbIgnore)
        input.registerInputDeviceListener(object : InputManager.InputDeviceListener {
            override fun onInputDeviceAdded(deviceId: Int) {
                input.getInputDevice(deviceId)?.let { push(scanner.added(facts(it), System.currentTimeMillis())) }
            }

            override fun onInputDeviceChanged(deviceId: Int) {
                input.getInputDevice(deviceId)?.let { push(scanner.changed(facts(it), System.currentTimeMillis())) }
            }

            override fun onInputDeviceRemoved(deviceId: Int) {
                push(scanner.removed(deviceId, System.currentTimeMillis()))
            }
        }, main)
    }

    fun setUsbIgnore(pairs: Set<String>) {
        store.usbIgnore = pairs
        push(scanner.setIgnore(pairs, System.currentTimeMillis()))
    }

    private fun push(change: ScannerWatch.Change?) {
        if (change == null) return
        activity?.pushEvent(
            "scanner",
            linkedMapOf("present" to change.present, "at" to Instant.ofEpochMilli(change.atMs).toString()),
        )
    }

    private fun facts(d: InputDevice) = InputFacts(
        id = d.id,
        name = d.name ?: "",
        external = if (Build.VERSION.SDK_INT >= 29) d.isExternal else null,
        virtual = d.isVirtual,
        vendorId = d.vendorId,
        productId = d.productId,
        keyboardSource = (d.sources and InputDevice.SOURCE_KEYBOARD) == InputDevice.SOURCE_KEYBOARD,
        alphabetic = d.keyboardType == InputDevice.KEYBOARD_TYPE_ALPHABETIC,
    )
}

/**
 * What the shell keeps across restarts and updates, in its own preferences:
 * the device id, the last plan's parts, the PIN door's count, the unlock window.
 * The kiosk cookie is not here -- it lives in the WebView's own profile.
 */
class Store(context: Context) {
    private val prefs: SharedPreferences = context.getSharedPreferences("kiosk", Context.MODE_PRIVATE)

    /** Made once, 32 hex like the page's own ids, so the tablet keeps its row on «Пристрої». */
    val deviceId: String
        get() {
            prefs.getString(K_DEVICE_ID, null)?.let { return it }
            val bytes = ByteArray(16).also { SecureRandom().nextBytes(it) }
            val made = bytes.joinToString("") { "%02x".format(it) }
            prefs.edit().putString(K_DEVICE_ID, made).commit()
            return made
        }

    fun screenPlan(): ScreenPlan? {
        val raw = prefs.getString(K_SCREEN, null) ?: return null
        val at = Instant.ofEpochMilli(prefs.getLong(K_SCREEN_AT, 0))
        return objectOf(raw)?.let { ScreenPlan.decode(it, at) }
    }

    fun saveScreen(screen: Map<String, Any?>, receivedAt: Instant) {
        prefs.edit().putString(K_SCREEN, Json.write(screen)).putLong(K_SCREEN_AT, receivedAt.toEpochMilli()).apply()
    }

    fun pinRecord(): PinRecord? = prefs.getString(K_PIN, null)?.let { objectOf(it) }?.let { PinRecord.decode(it) }

    fun savePin(pin: Map<String, Any?>) {
        prefs.edit().putString(K_PIN, Json.write(pin)).apply()
    }

    fun shellOffer(): ShellOffer? = prefs.getString(K_SHELL, null)?.let { objectOf(it) }?.let { ShellOffer.decode(it) }

    fun saveShell(shell: Map<String, Any?>) {
        prefs.edit().putString(K_SHELL, Json.write(shell)).apply()
    }

    var usbIgnore: Set<String>
        get() = prefs.getStringSet(K_USB_IGNORE, emptySet())?.toSet() ?: emptySet()
        set(value) {
            prefs.edit().putStringSet(K_USB_IGNORE, value).apply()
        }

    var pinState: PinDoorState
        get() = PinDoorState(
            failures = prefs.getInt(K_PIN_FAILURES, 0),
            level = prefs.getInt(K_PIN_LEVEL, 0),
            lockedUntilMs = prefs.getLong(K_PIN_LOCKED, 0),
        )
        set(value) {
            prefs.edit()
                .putInt(K_PIN_FAILURES, value.failures)
                .putInt(K_PIN_LEVEL, value.level)
                .putLong(K_PIN_LOCKED, value.lockedUntilMs)
                .commit()
        }

    var unlockedUntilMs: Long
        get() = prefs.getLong(K_UNLOCKED_UNTIL, 0)
        set(value) {
            prefs.edit().putLong(K_UNLOCKED_UNTIL, value).commit()
        }

    var lastActivityMs: Long
        get() = prefs.getLong(K_LAST_ACTIVITY, 0)
        set(value) {
            prefs.edit().putLong(K_LAST_ACTIVITY, value).apply()
        }

    /** Set by the first `alive` the page ever sends; only then does the watchdog reload a silent page. */
    var pageSpeaksAlive: Boolean
        get() = prefs.getBoolean(K_PAGE_ALIVE, false)
        set(value) {
            prefs.edit().putBoolean(K_PAGE_ALIVE, value).apply()
        }

    var updateNote: String?
        get() = prefs.getString(K_UPDATE_NOTE, null)
        set(value) {
            prefs.edit().putString(K_UPDATE_NOTE, value).apply()
        }

    @Suppress("UNCHECKED_CAST")
    private fun objectOf(raw: String): Map<String, Any?>? = try {
        Json.parse(raw) as? Map<String, Any?>
    } catch (e: Json.ParseError) {
        null
    }

    private companion object {
        const val K_DEVICE_ID = "device_id"
        const val K_SCREEN = "screen"
        const val K_SCREEN_AT = "screen_at"
        const val K_PIN = "pin"
        const val K_SHELL = "shell"
        const val K_USB_IGNORE = "usb_ignore"
        const val K_PIN_FAILURES = "pin_failures"
        const val K_PIN_LEVEL = "pin_level"
        const val K_PIN_LOCKED = "pin_locked_until"
        const val K_UNLOCKED_UNTIL = "unlocked_until"
        const val K_LAST_ACTIVITY = "last_activity"
        const val K_PAGE_ALIVE = "page_speaks_alive"
        const val K_UPDATE_NOTE = "update_note"
    }
}
