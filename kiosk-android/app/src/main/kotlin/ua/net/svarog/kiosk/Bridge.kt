package ua.net.svarog.kiosk

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import java.time.Instant
import ua.net.svarog.kiosk.core.Floors
import ua.net.svarog.kiosk.core.KioskPlan
import ua.net.svarog.kiosk.core.Messages
import ua.net.svarog.kiosk.core.UnlockWindow
import ua.net.svarog.kiosk.core.bool
import ua.net.svarog.kiosk.core.obj

/**
 * The calls the page may make (P-144 D4, P-150 D2/D5). Every request gets
 * exactly one answer; what the shell does after answering (a reload, a reboot)
 * is posted so that the answer leaves first.
 *
 * P-154 D2.6, said plainly: a script injected into the station page can still do
 * everything the page can, a reload, a reboot every ten minutes, a USB pulse a
 * minute, a wrong screen plan until the next beat. It can no longer open the
 * tablet, retire it, replace its PIN or feed it an update offer -- those come
 * only by the shell's own request ([Orders]).
 */
class Bridge(private val activity: KioskActivity) {
    private val context: Context get() = activity

    fun handle(request: Messages.Request): String {
        val id = request.id
        val args = request.args
        return when (request.call) {
            "hello" -> Messages.ok(id, info(takeCounters = false))
            "info" -> Messages.ok(id, info(takeCounters = true))
            "reload" -> {
                Kiosk.main.post { activity.loadStart() }
                Messages.ok(id)
            }
            "reboot" -> {
                if (!Policies.isOwner(context)) return Messages.error(id, Messages.E_NOT_OWNER)
                // P-154 D2.5: not sooner than ten minutes after the previous one, kept across the reboot.
                val now = System.currentTimeMillis()
                if (!Floors.PAGE_REBOOT.allows(Kiosk.store.lastPageRebootMs, now)) {
                    return Messages.error(id, Messages.E_TOO_SOON)
                }
                Kiosk.store.lastPageRebootMs = now
                Kiosk.main.postDelayed({
                    Policies.step("reboot") { Policies.dpm(context).reboot(Policies.admin(context)) }
                }, 500)
                Messages.ok(id)
            }
            "setScreenPlan" -> setPlan(id, args)
            "alive" -> {
                Kiosk.lastAliveMs = System.currentTimeMillis()
                Kiosk.seated = args.bool("seated")
                if (!Kiosk.store.pageSpeaksAlive) Kiosk.store.pageSpeaksAlive = true
                Updater.maybeInstall(context)
                Messages.ok(id)
            }
            "usbPulse" -> usbPulse(id)
            else -> Messages.error(id, Messages.E_UNKNOWN_CALL)
        }
    }

    /**
     * The screen plan, the USB ignore list and the `shell_mark`. A `pin` or a
     * `shell` the page still sends is not kept (P-154 D2.1): `accepted` says false
     * for both, always, and the shell asks its own route instead.
     */
    private fun setPlan(id: Any, args: Map<String, Any?>): String {
        val now = Instant.now()
        val plan = KioskPlan.decode(args, now)
        if (plan.screen != null) args.obj("screen")?.let { Kiosk.store.saveScreen(it, now) }
        plan.usbIgnore?.let { Kiosk.setUsbIgnore(it) }
        plan.shellMark?.let { Orders.onMark(context, it) }
        ScreenController.evaluate(context)
        val target = ScreenController.current(now)
        return Messages.ok(
            id,
            mapOf(
                "screen" to mapOf("want" to if (target.want) "on" else "off", "until" to target.until?.toString()),
                "accepted" to mapOf(
                    "screen" to (plan.screen != null),
                    "usb" to (plan.usbIgnore != null),
                    "shell_mark" to (plan.shellMark != null),
                    "pin" to false,
                    "shell" to false,
                ),
            ),
        )
    }

    /**
     * P-150 D5: USB data signaling off for two seconds, then on, where the
     * tablet allows it. Only on the site's command -- nothing pulses by itself.
     */
    private fun usbPulse(id: Any): String {
        if (!pulseSupported()) return Messages.error(id, Messages.E_UNSUPPORTED)
        // P-154 D2.5: at most once a minute, on the boot clock.
        val now = SystemClock.elapsedRealtime()
        if (!Floors.USB_PULSE.allows(Kiosk.lastUsbPulseMs, now)) return Messages.error(id, Messages.E_TOO_SOON)
        Kiosk.lastUsbPulseMs = now
        val dpm = Policies.dpm(context)
        return try {
            dpm.setUsbDataSignalingEnabled(false)
            Kiosk.main.postDelayed({ Policies.step("usb on") { dpm.setUsbDataSignalingEnabled(true) } }, 2_000)
            Messages.ok(id)
        } catch (e: Exception) {
            Policies.step("usb on after a failure") { dpm.setUsbDataSignalingEnabled(true) }
            Messages.error(id, Messages.E_FAILED)
        }
    }

    private fun pulseSupported(): Boolean =
        Build.VERSION.SDK_INT >= 31 && Policies.isOwner(context) &&
            try {
                Policies.dpm(context).canUsbDataSignalingBeDisabled()
            } catch (e: Exception) {
                false
            }

    /** What `info` answers -- the beat's fields, read natively (P-144 D4, P-150 D2). */
    fun info(takeCounters: Boolean): Map<String, Any?> {
        val now = System.currentTimeMillis()
        val battery = context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = battery?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = battery?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        val plugged = battery?.getIntExtra(BatteryManager.EXTRA_PLUGGED, -1) ?: -1
        val power = context.getSystemService(PowerManager::class.java)
        val target = ScreenController.current()
        val scan = if (takeCounters) Kiosk.scanner.read(now) else Kiosk.scanner.peek(now)
        val metrics = context.resources.displayMetrics
        return linkedMapOf(
            "carrier" to "prometheya",
            "app" to "Прометея ${BuildConfig.VERSION_NAME}",
            "version" to BuildConfig.VERSION_NAME,
            "version_code" to BuildConfig.VERSION_CODE,
            "debug" to BuildConfig.DEBUG,
            "device_id" to Kiosk.store.deviceId,
            "model" to Build.MODEL,
            "manufacturer" to Build.MANUFACTURER,
            "android" to Build.VERSION.RELEASE,
            "sdk" to Build.VERSION.SDK_INT,
            "charge" to if (level >= 0 && scale > 0) level * 100 / scale else null,
            "cable" to if (plugged >= 0) plugged != 0 else null,
            "plugged" to when (plugged) {
                0 -> "none"
                BatteryManager.BATTERY_PLUGGED_AC -> "ac"
                BatteryManager.BATTERY_PLUGGED_USB -> "usb"
                BatteryManager.BATTERY_PLUGGED_WIRELESS -> "wireless"
                else -> null
            },
            "battery_status" to batteryWord(battery?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1),
            "ap" to AccessPoint.report(context),
            "screen" to linkedMapOf(
                "on" to power.isInteractive,
                "want" to if (target.want) "on" else "off",
                "until" to target.until?.toString(),
                "width" to metrics.widthPixels,
                "height" to metrics.heightPixels,
            ),
            "device_owner" to Policies.isOwner(context),
            "locked" to activity.inLockTask(),
            "unlocked_until" to Kiosk.windowEndsAtMs()?.let { Instant.ofEpochMilli(it).toString() },
            "door" to when (Kiosk.openDoor()) {
                UnlockWindow.Kind.SITE -> "site"
                UnlockWindow.Kind.NONE -> null
            },
            // P-154 D1.3: what the last screen-lock check found, and when the shell cleared one.
            "screen_lock" to LockedStore(context).screenLock,
            "screen_lock_cleared_at" to LockedStore(context).screenLockClearedAtMs.takeIf { it > 0 }
                ?.let { Instant.ofEpochMilli(it).toString() },
            "scanner" to linkedMapOf(
                "present" to scan.present,
                "name" to scan.name,
                "lost_at" to scan.lostAtMs?.let { Instant.ofEpochMilli(it).toString() },
                "returned_at" to scan.returnedAtMs?.let { Instant.ofEpochMilli(it).toString() },
                "losses" to scan.losses,
                "absent_ms" to scan.absentMs,
            ),
            "usb_pulse" to if (pulseSupported()) "supported" else "unsupported",
            "update" to Updater.note,
        )
    }
}

/**
 * «Т-17a»: whether the battery is really charging. `plugged` says only that a cable
 * is in: at Samsung's 80 % limit the cable is in and nothing charges.
 */
internal fun batteryWord(status: Int): String? = when (status) {
    BatteryManager.BATTERY_STATUS_CHARGING -> "charging"
    BatteryManager.BATTERY_STATUS_FULL -> "full"
    BatteryManager.BATTERY_STATUS_NOT_CHARGING -> "not_charging"
    BatteryManager.BATTERY_STATUS_DISCHARGING -> "discharging"
    else -> null
}
