package ua.net.svarog.kiosk

import android.content.Context
import android.content.SharedPreferences
import android.hardware.input.InputManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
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
import ua.net.svarog.kiosk.core.UnlockWindow
import ua.net.svarog.kiosk.core.UpdateBackoff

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

    /** Which boot this is: a door's window from an earlier one is void (P-144 D9). -1 where unknown. */
    var boot: Int = -1
        private set
    private var activityRef: WeakReference<KioskActivity>? = null
    val main = Handler(Looper.getMainLooper())

    /** What the page last said in `alive` (P-144 D7, D8). */
    var lastAliveMs: Long = 0
    var seated: Boolean? = null

    /** The last scan or touch, in memory; written to the store at most twice a minute. */
    var lastActivityMs: Long = 0
        private set
    private var lastActivitySavedMs = 0L

    /** The boot-clock time the shell last lit the screen itself (`ScreenClock.isOwnWake`); 0: not this boot. */
    var ownWakeAtMs: Long = 0

    /** The boot-clock time of the last `usbPulse` the page asked for (P-154 D2.5). */
    var lastUsbPulseMs: Long = 0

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
        // Only a debug build may carry the emulator smoke's cleartext origin («Т-14e»).
        origin = Origin.parse(BuildConfig.ORIGIN, emulatorCleartext = BuildConfig.DEBUG)
        store = Store(app)
        boot = Settings.Global.getInt(app.contentResolver, Settings.Global.BOOT_COUNT, -1)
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

    /** Door 1 is open: the lock task and the status bar are down. */
    val unlocked: Boolean get() = openDoor() == UnlockWindow.Kind.SITE

    /** A door's window is open (since P-154 D1.1 only door 1 has one). */
    val windowOpen: Boolean get() = openDoor() != UnlockWindow.Kind.NONE

    /** «Зняти кіоск» waiting for a hand on the tablet (P-154 D2.3); drawn by the activity. */
    var retireCard: ua.net.svarog.kiosk.core.RetireCard? = null

    fun openDoor(): UnlockWindow.Kind {
        val w = store.window
        return if (w.isOpen(SystemClock.elapsedRealtime(), boot)) w.kind else UnlockWindow.Kind.NONE
    }

    /** The open window's end in wall time, for the page only; the shell itself never reads it back. */
    fun windowEndsAtMs(): Long? {
        val left = store.window.remainingMs(SystemClock.elapsedRealtime(), boot)
        return if (left > 0) System.currentTimeMillis() + left else null
    }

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

    /** The record of the shell's own orders route (P-154 D2.2); null: the site has none, the door is shut. */
    fun savePin(pin: PinRecord?) {
        val edit = prefs.edit()
        if (pin == null) edit.remove(K_PIN) else edit.putString(K_PIN, Json.write(pin.encode()))
        edit.commit()
    }

    fun shellOffer(): ShellOffer? = prefs.getString(K_SHELL, null)?.let { objectOf(it) }?.let { ShellOffer.decode(it) }

    fun saveShell(shell: ShellOffer?) {
        val edit = prefs.edit()
        if (shell == null) edit.remove(K_SHELL) else edit.putString(K_SHELL, Json.write(shell.encode()))
        edit.apply()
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

    /** The open door, on the boot clock (`elapsedRealtime`), never the wall clock. */
    var window: UnlockWindow
        get() {
            val kind = prefs.getString(K_DOOR_KIND, null)
                ?.let { name -> UnlockWindow.Kind.values().firstOrNull { it.name == name } }
                ?: return UnlockWindow.CLOSED
            return UnlockWindow(kind, prefs.getLong(K_DOOR_DEADLINE, 0), prefs.getInt(K_DOOR_BOOT, -1))
        }
        set(value) {
            prefs.edit()
                .putString(K_DOOR_KIND, value.kind.name)
                .putLong(K_DOOR_DEADLINE, value.deadlineElapsedMs)
                .putInt(K_DOOR_BOOT, value.boot)
                .commit()
        }

    /** P-154 D2.5: the wall time of the last reboot the page ordered, kept across that reboot. */
    var lastPageRebootMs: Long
        get() = prefs.getLong(K_PAGE_REBOOT, 0)
        set(value) {
            prefs.edit().putLong(K_PAGE_REBOOT, value).commit()
        }

    /** The wait of the last refused update (P-144 D8); survives a restart, so a crash loop cannot skip it. */
    var updateBackoff: UpdateBackoff?
        get() {
            val sha = prefs.getString(K_UPD_SHA, null) ?: return null
            return UpdateBackoff(
                prefs.getLong(K_UPD_VERSION, 0), sha, prefs.getInt(K_UPD_FAILURES, 0), prefs.getLong(K_UPD_NEXT, 0),
            )
        }
        set(value) {
            val edit = prefs.edit()
            if (value == null) {
                edit.remove(K_UPD_SHA).remove(K_UPD_VERSION).remove(K_UPD_FAILURES).remove(K_UPD_NEXT)
            } else {
                edit.putString(K_UPD_SHA, value.sha256).putLong(K_UPD_VERSION, value.versionCode)
                    .putInt(K_UPD_FAILURES, value.failures).putLong(K_UPD_NEXT, value.nextTryMs)
            }
            edit.apply()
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
        const val K_DOOR_KIND = "door_kind"
        const val K_DOOR_DEADLINE = "door_deadline_elapsed"
        const val K_DOOR_BOOT = "door_boot"
        const val K_PAGE_REBOOT = "page_reboot_at"
        const val K_UPD_VERSION = "update_wait_version"
        const val K_UPD_SHA = "update_wait_sha256"
        const val K_UPD_FAILURES = "update_wait_failures"
        const val K_UPD_NEXT = "update_wait_next"
        const val K_LAST_ACTIVITY = "last_activity"
        const val K_PAGE_ALIVE = "page_speaks_alive"
        const val K_UPDATE_NOTE = "update_note"
    }
}

/**
 * P-154 D1.3 -- what a locked boot needs, in device-protected storage, so it is
 * readable before anybody has unlocked the tablet: the reset token (32 random
 * bytes made at the first start as the owner; never in a log or the bridge), what
 * the last screen-lock check found, and the mark of an unfinished «Зняти кіоск».
 * Nothing else lives here; the rest of the shell's state stays in
 * credential-encrypted storage ([Store]).
 */
class LockedStore(context: Context) {
    private val prefs: SharedPreferences =
        context.createDeviceProtectedStorageContext().getSharedPreferences("kiosk_device", Context.MODE_PRIVATE)

    var resetToken: ByteArray?
        get() = prefs.getString(K_RESET_TOKEN, null)?.let { PinRecord.hex(it) }?.takeIf { it.size == 32 }
        set(value) {
            val edit = prefs.edit()
            if (value == null) edit.remove(K_RESET_TOKEN) else edit.putString(K_RESET_TOKEN, value.joinToString("") { "%02x".format(it) })
            edit.commit()
        }

    /** P-234 A2: «Зняти кіоск» has begun; every start of the shell finishes it before anything else. */
    var retiring: Boolean
        get() = prefs.getBoolean(K_RETIRING, false)
        set(value) {
            val edit = prefs.edit()
            if (value) edit.putBoolean(K_RETIRING, true) else edit.remove(K_RETIRING)
            edit.commit()
        }

    /** What the last screen-lock check found (`none` / `cleared` / `stuck`), and when it was cleared. */
    val screenLock: String get() = prefs.getString(K_SCREEN_LOCK, "none") ?: "none"
    val screenLockClearedAtMs: Long get() = prefs.getLong(K_SCREEN_LOCK_AT, 0)

    fun noteScreenLock(state: String, nowMs: Long) {
        val edit = prefs.edit().putString(K_SCREEN_LOCK, state)
        if (state == "cleared") edit.putLong(K_SCREEN_LOCK_AT, nowMs)
        edit.commit()
    }

    private companion object {
        const val K_RESET_TOKEN = "reset_token"
        const val K_RETIRING = "retiring"
        const val K_SCREEN_LOCK = "screen_lock"
        const val K_SCREEN_LOCK_AT = "screen_lock_cleared_at"
    }
}
