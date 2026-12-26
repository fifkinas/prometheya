package ua.net.svarog.kiosk

import android.Manifest
import android.app.AlarmManager
import android.app.KeyguardManager
import android.app.PendingIntent
import android.app.admin.DevicePolicyManager
import android.app.admin.SystemUpdatePolicy
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.SystemClock
import android.util.Log
import java.security.SecureRandom
import ua.net.svarog.kiosk.core.HomeDoor
import ua.net.svarog.kiosk.core.OpenWindow
import ua.net.svarog.kiosk.core.PlaceGrant
import ua.net.svarog.kiosk.core.Restrictions
import ua.net.svarog.kiosk.core.Retire
import ua.net.svarog.kiosk.core.UnlockWindow

/**
 * The lock is Android's own (P-144 D2): the app is the Device Owner, the
 * lock-task package and the persistent HOME. Applied on every start, idempotently;
 * a call the device refuses is logged and the rest still apply.
 */
object Policies {
    private const val TAG = "PrometheyaKiosk"

    /** System updates install only in the night window, 22:00-05:00. */
    private const val UPDATE_FROM_MIN = 22 * 60
    private const val UPDATE_TO_MIN = 5 * 60

    fun admin(context: Context) = ComponentName(context, AdminReceiver::class.java)

    fun dpm(context: Context): DevicePolicyManager = context.getSystemService(DevicePolicyManager::class.java)

    fun isOwner(context: Context): Boolean = dpm(context).isDeviceOwnerApp(context.packageName)

    /** The policies hold: the shell is the owner and no «Зняти кіоск» is under way. */
    fun inForce(context: Context): Boolean = isOwner(context) && !LockedStore(context).retiring

    /** P-154 D1.2: the one list, lifted whole by [Doors.retire]; an open window has its own exception. */
    private fun restrictions(): List<String> =
        Restrictions.now(Build.VERSION.SDK_INT, release = !BuildConfig.DEBUG, windowOpen = Kiosk.unlocked)

    fun apply(context: Context) {
        // P-234 A2: a «Зняти кіоск» the last process did not finish is finished here, and nothing is applied.
        if (Doors.finishRetire(context)) return
        if (!isOwner(context)) return
        val dpm = dpm(context)
        val admin = admin(context)
        val pkg = context.packageName
        val acts = OwnerCalls(context)
        // Ours alone, always (P-154 D1.1): no Settings package ever joins the lock task.
        step("lock task packages") { dpm.setLockTaskPackages(admin, arrayOf(pkg)) }
        // No home, no recents, no notifications, no power menu inside the lock.
        step("lock task features") { dpm.setLockTaskFeatures(admin, DevicePolicyManager.LOCK_TASK_FEATURE_NONE) }
        // Always, door 1's window included: there the activity hands Home on by itself («Т-14f»).
        HomeDoor.takeBack(OwnerCalls.ours(context), acts)
        step("keyguard") { dpm.setKeyguardDisabled(admin, true) }
        step("status bar") { dpm.setStatusBarDisabled(admin, !Kiosk.unlocked) }
        for (restriction in restrictions()) acts.setRestriction(restriction, on = true)
        // A release build closes adb (it is in the list); the bench's debug build keeps it open.
        if (BuildConfig.DEBUG) {
            step("debugging open") { dpm.clearUserRestriction(admin, Restrictions.DEBUGGING_FEATURES) }
        }
        // Beside the list (P-154 D1.2): no accessibility service of anybody else's,
        // the system's own stay; the clock from the network, never typed.
        step("accessibility services") { dpm.setPermittedAccessibilityServices(admin, emptyList()) }
        if (Build.VERSION.SDK_INT >= 30) {
            step("network time") { dpm.setAutoTimeEnabled(admin, true) }
        } else {
            @Suppress("DEPRECATION")
            step("network time") { dpm.setAutoTimeRequired(admin, true) }
        }
        step("system updates") {
            dpm.setSystemUpdatePolicy(admin, SystemUpdatePolicy.createWindowedInstallPolicy(UPDATE_FROM_MIN, UPDATE_TO_MIN))
        }
        if (Build.VERSION.SDK_INT >= 33) {
            step("notifications") {
                dpm.setPermissionGrantState(
                    admin, pkg, Manifest.permission.POST_NOTIFICATIONS,
                    DevicePolicyManager.PERMISSION_GRANT_STATE_GRANTED,
                )
            }
        }
        // A13-S3: `usbPulse` switches the data lines back on by a timer in memory, the policy
        // outlives the process, and a scanner without them is dead until somebody says «on».
        if (Build.VERSION.SDK_INT >= 31) {
            step("usb data on") { if (!dpm.isUsbDataSignalingEnabled) dpm.setUsbDataSignalingEnabled(true) }
        }
        // «Т-17a»: for the access point's id alone (`AccessPoint.kt`).
        for (refused in PlaceGrant.take(Build.VERSION.SDK_INT, acts)) Log.w(TAG, "not granted: $refused")
        ScreenLock.keep(context)
    }

    fun step(what: String, block: () -> Unit) {
        try {
            block()
        } catch (e: Exception) {
            Log.w(TAG, "policy refused: $what", e)
        }
    }
}

/**
 * P-154 D1.3 -- a screen lock somebody set is removed by the shell. Door 1 still
 * leads into Settings, and no restriction stops a person setting a PIN there; a
 * PIN set in the window would strand the tablet at its next reboot, because the
 * keyguard stops being disabled. At the first start as the owner the shell makes
 * a reset token (32 random bytes, active at once because no lock exists yet);
 * when a door closes and at every start, a secure lock is cleared with
 * `resetPasswordWithToken(admin, "", token, 0)` and the keyguard disabled again.
 * `info` says what the last check found: `screen_lock: none | cleared | stuck`.
 *
 * Everything here reads device-protected storage only ([LockedStore]), so the
 * locked boot runs it before the first unlock: a PIN set in door 1 followed by a
 * restart from the power menu would otherwise leave the tablet at the keyguard.
 */
object ScreenLock {
    const val NONE = "none"
    const val CLEARED = "cleared"
    const val STUCK = "stuck"

    fun keep(context: Context) {
        if (!Policies.inForce(context)) return
        val dpm = Policies.dpm(context)
        val admin = Policies.admin(context)
        val secure = context.getSystemService(KeyguardManager::class.java).isDeviceSecure
        val store = LockedStore(context)
        if (!secure) {
            // No lock now: the moment a token becomes active at once. Made once and kept.
            val active = try {
                dpm.isResetPasswordTokenActive(admin)
            } catch (e: Exception) {
                false
            }
            if (!active) {
                val token = store.resetToken ?: ByteArray(32).also { SecureRandom().nextBytes(it) }
                Policies.step("reset token") {
                    if (dpm.setResetPasswordToken(admin, token)) store.resetToken = token
                }
            }
            store.noteScreenLock(NONE, System.currentTimeMillis())
            return
        }
        val token = store.resetToken
        val cleared = token != null && try {
            dpm.resetPasswordWithToken(admin, "", token, 0)
        } catch (e: Exception) {
            Log.w("PrometheyaKiosk", "screen lock not cleared", e)
            false
        }
        if (cleared) {
            Policies.step("keyguard after the clear") { dpm.setKeyguardDisabled(admin, true) }
            store.noteScreenLock(CLEARED, System.currentTimeMillis())
        } else {
            store.noteScreenLock(STUCK, System.currentTimeMillis())
        }
    }
}

/**
 * The way out (P-144 D9 as P-154 D1 and D2 changed it). Door 1 (`open_tablet`)
 * and «Зняти кіоск» (`retire_kiosk`) arrive only as orders the shell fetched
 * itself ([Orders]); the bridge cannot ask for either. The offline door is the PIN
 * on the «Немає зв'язку» card, and opens the shell's own Wi-Fi card ([OfflineCard])
 * inside the lock task -- never Android's Settings.
 */
object Doors {
    const val ACTION_RELOCK = "ua.net.svarog.kiosk.RELOCK"
    const val MAX_UNLOCK_MINUTES = UnlockWindow.MAX_MINUTES

    /**
     * Door 1: drops the lock for [minutes] (≤ 10) and relocks by itself. The
     * deadline is on the boot clock, so moving the date neither stretches nor
     * cuts it, and a reboot inside the window ends it. Returns the end in wall time.
     */
    fun unlock(context: Context, minutes: Long): Long {
        val now = SystemClock.elapsedRealtime()
        val window = UnlockWindow.open(UnlockWindow.Kind.SITE, minutes, now, Kiosk.boot)
        Kiosk.store.window = window
        Kiosk.activity?.leaveLockTask()
        if (Policies.inForce(context)) {
            Policies.step("status bar open") { Policies.dpm(context).setStatusBarDisabled(Policies.admin(context), false) }
            OpenWindow.begin(Build.VERSION.SDK_INT, OwnerCalls(context))
        }
        // The Home button the window is for has to be seen.
        Kiosk.activity?.dressSystemBars()
        armRelock(context, window.deadlineElapsedMs)
        return System.currentTimeMillis() + (window.deadlineElapsedMs - now)
    }

    /**
     * Ends any window without bringing the page forward: the allowlist back to
     * ours alone, the status bar off, location on and its settings shut, a screen
     * lock set inside the window cleared (P-154 D1.3). A boot calls it before
     * anything else.
     */
    fun closeWindow(context: Context) {
        Kiosk.store.window = UnlockWindow.CLOSED
        if (Policies.inForce(context)) {
            val dpm = Policies.dpm(context)
            val admin = Policies.admin(context)
            Policies.step("lock task packages restored") { dpm.setLockTaskPackages(admin, arrayOf(context.packageName)) }
            Policies.step("status bar closed") { dpm.setStatusBarDisabled(admin, true) }
            OpenWindow.end(Build.VERSION.SDK_INT, OwnerCalls(context))
            ScreenLock.keep(context)
        }
    }

    fun relock(context: Context) {
        closeWindow(context)
        context.startActivity(
            Intent(context, KioskActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT)
                .setAction(ACTION_RELOCK),
        )
    }

    /**
     * «Зняти кіоск»: the shell gives up Device Owner, so a tablet can be retired
     * -- and the fleet rescued if the signing key is ever lost -- without a
     * factory reset. Reached only from the native card a person held for three
     * seconds (P-154 D2.3). Lifts exactly the list [Policies.apply] set; the order
     * of the steps, and what a kill between two of them does, are [Retire]'s.
     */
    fun retire(context: Context) {
        if (!Policies.isOwner(context)) return
        Retire.run(Build.VERSION.SDK_INT, OwnerCalls.ours(context), OwnerCalls(context))
        Log.i("PrometheyaKiosk", "retired: still the owner ${Policies.isOwner(context)}")
        letGo(context)
    }

    /** P-234 A2: true when the last process left a retire unfinished; it is finished here. */
    fun finishRetire(context: Context): Boolean {
        val found = Retire.finish(Build.VERSION.SDK_INT, OwnerCalls.ours(context), OwnerCalls(context))
        if (found) {
            Log.i("PrometheyaKiosk", "an unfinished retire: still the owner ${Policies.isOwner(context)}")
            letGo(context)
        }
        return found
    }

    /** A retired shell is an ordinary app: no service holds its process, the bars are back, and Home leaves it. */
    private fun letGo(context: Context) {
        if (Policies.isOwner(context)) return
        KeepAliveService.stop(context)
        Kiosk.activity?.dressSystemBars()
        // An unfinished retire is finished by a fresh start, whose lock Android has not reported yet.
        Kiosk.main.postDelayed({ Kiosk.activity?.leaveStrayLock() }, KioskActivity.FRESH_START_MS)
    }

    private fun relockIntent(context: Context): PendingIntent = PendingIntent.getBroadcast(
        context, 2,
        Intent(context, AlarmReceiver::class.java).setAction(ACTION_RELOCK),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun armRelock(context: Context, atElapsedMs: Long) {
        val am = context.getSystemService(AlarmManager::class.java)
        exact(am, atElapsedMs, relockIntent(context), AlarmManager.ELAPSED_REALTIME_WAKEUP)
    }

    /** RTC for the screen plan's wall-clock boundaries; the boot clock for a door's relock. */
    fun exact(am: AlarmManager, atMs: Long, pi: PendingIntent, type: Int = AlarmManager.RTC_WAKEUP) {
        if (Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) {
            am.setExactAndAllowWhileIdle(type, atMs, pi)
        } else {
            am.setAndAllowWhileIdle(type, atMs, pi)
        }
    }
}
