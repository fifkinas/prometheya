package ua.net.svarog.kiosk

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.os.Build
import android.os.PowerManager
import java.time.Instant
import ua.net.svarog.kiosk.core.KioskPlan
import ua.net.svarog.kiosk.core.Messages
import ua.net.svarog.kiosk.core.UnlockWindow
import ua.net.svarog.kiosk.core.bool
import ua.net.svarog.kiosk.core.long
import ua.net.svarog.kiosk.core.obj

/**
 * The calls the page may make (P-144 D4, P-150 D2/D5). Every request gets
 * exactly one answer; what the shell does after answering (a reload, a reboot)
 * is posted so that the answer leaves first.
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
            "unlock" -> {
                if (!Policies.isOwner(context)) return Messages.error(id, Messages.E_NOT_OWNER)
                val minutes = args.long("minutes") ?: Doors.MAX_UNLOCK_MINUTES
                if (minutes !in 1..Doors.MAX_UNLOCK_MINUTES) return Messages.error(id, Messages.E_BAD_ARGS)
                val until = Doors.unlock(context, minutes)
                Messages.ok(id, mapOf("until" to Instant.ofEpochMilli(until).toString()))
            }
            "retire" -> {
                if (args.bool("confirm") != true) return Messages.error(id, Messages.E_BAD_ARGS)
                if (!Policies.isOwner(context)) return Messages.error(id, Messages.E_NOT_OWNER)
                Kiosk.main.postDelayed({ Doors.retire(context) }, 500)
                Messages.ok(id)
            }
            "usbPulse" -> usbPulse(id)
            else -> Messages.error(id, Messages.E_UNKNOWN_CALL)
        }
    }

    private fun setPlan(id: Any, args: Map<String, Any?>): String {
        val now = Instant.now()
        val plan = KioskPlan.decode(args, now)
        if (plan.screen != null) args.obj("screen")?.let { Kiosk.store.saveScreen(it, now) }
        if (plan.pin != null) args.obj("pin")?.let { Kiosk.store.savePin(it) }
        plan.usbIgnore?.let { Kiosk.setUsbIgnore(it) }
        plan.shell?.let { offer ->
            args.obj("shell")?.let { Kiosk.store.saveShell(it) }
            Updater.consider(context, offer)
        }
        ScreenController.evaluate(context)
        val target = ScreenController.current(now)
        return Messages.ok(
            id,
            mapOf(
                "screen" to mapOf("want" to if (target.want) "on" else "off", "until" to target.until?.toString()),
                "accepted" to mapOf(
                    "screen" to (plan.screen != null),
                    "pin" to (plan.pin != null),
                    "usb" to (plan.usbIgnore != null),
                    "shell" to (plan.shell != null),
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
                UnlockWindow.Kind.WIFI -> "wifi"
                UnlockWindow.Kind.NONE -> null
            },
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
