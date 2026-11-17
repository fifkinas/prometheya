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
import android.content.IntentFilter
import android.os.Build
import android.os.SystemClock
import android.util.Log
import java.security.SecureRandom
import ua.net.svarog.kiosk.core.Restrictions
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

    /** P-154 D1.2: the one list, read here and by [Doors.retire]. */
    fun restrictions(): List<String> = Restrictions.always(Build.VERSION.SDK_INT, release = !BuildConfig.DEBUG)

    fun apply(context: Context) {
        if (!isOwner(context)) return
        val dpm = dpm(context)
        val admin = admin(context)
        val pkg = context.packageName
        // Ours alone, always (P-154 D1.1): no Settings package ever joins the lock task.
        step("lock task packages") { dpm.setLockTaskPackages(admin, arrayOf(pkg)) }
        // No home, no recents, no notifications, no power menu inside the lock.
        step("lock task features") { dpm.setLockTaskFeatures(admin, DevicePolicyManager.LOCK_TASK_FEATURE_NONE) }
        step("persistent HOME") {
            val home = IntentFilter(Intent.ACTION_MAIN).apply {
                addCategory(Intent.CATEGORY_HOME)
                addCategory(Intent.CATEGORY_DEFAULT)
            }
            dpm.addPersistentPreferredActivity(admin, home, ComponentName(context, KioskActivity::class.java))
        }
        step("keyguard") { dpm.setKeyguardDisabled(admin, true) }
        step("status bar") { dpm.setStatusBarDisabled(admin, !Kiosk.unlocked) }
        for (restriction in restrictions()) step(restriction) { dpm.addUserRestriction(admin, restriction) }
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
        if (!Policies.isOwner(context)) return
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
 * and «Зняти кіоск» (`retire_kiosk`) arrive only as orders the shell fetched itself ([Orders]); the bridge cannot ask for either. The offline door
 * is the PIN on the «Немає зв'язку» card, and opens the shell's own Wi-Fi card
 * ([OfflineCard]) inside the lock task -- never Android's Settings.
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
        if (Policies.isOwner(context)) {
            Policies.step("status bar open") { Policies.dpm(context).setStatusBarDisabled(Policies.admin(context), false) }
        }
        armRelock(context, window.deadlineElapsedMs)
        return System.currentTimeMillis() + (window.deadlineElapsedMs - now)
    }

    /**
     * Ends any window without bringing the page forward: the allowlist back to
     * ours alone, the status bar off, a screen lock set inside the window cleared
     * (P-154 D1.3). A boot calls it before anything else.
     */
    fun closeWindow(context: Context) {
        Kiosk.store.window = UnlockWindow.CLOSED
        if (Policies.isOwner(context)) {
            val dpm = Policies.dpm(context)
            val admin = Policies.admin(context)
            Policies.step("lock task packages restored") { dpm.setLockTaskPackages(admin, arrayOf(context.packageName)) }
            Policies.step("status bar closed") { dpm.setStatusBarDisabled(admin, true) }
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
     * seconds (P-154 D2.3). Lifts exactly the list [Policies.apply] set.
     */
    fun retire(context: Context) {
        if (!Policies.isOwner(context)) return
        val dpm = Policies.dpm(context)
        val admin = Policies.admin(context)
        Kiosk.activity?.leaveLockTask()
        Policies.step("lock task packages cleared") { dpm.setLockTaskPackages(admin, emptyArray()) }
        Policies.step("HOME cleared") { dpm.clearPackagePersistentPreferredActivities(admin, context.packageName) }
        Policies.step("status bar") { dpm.setStatusBarDisabled(admin, false) }
        Policies.step("keyguard") { dpm.setKeyguardDisabled(admin, false) }
        for (r in Restrictions.everything(Build.VERSION.SDK_INT)) {
            Policies.step("clear $r") { dpm.clearUserRestriction(admin, r) }
        }
        Policies.step("accessibility services") { dpm.setPermittedAccessibilityServices(admin, null) }
        Policies.step("reset token") {
            dpm.clearResetPasswordToken(admin)
            LockedStore(context).resetToken = null
        }
        Policies.step("system updates") { dpm.setSystemUpdatePolicy(admin, null) }
        @Suppress("DEPRECATION")
        Policies.step("device owner") { dpm.clearDeviceOwnerApp(context.packageName) }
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
