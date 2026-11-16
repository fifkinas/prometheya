package ua.net.svarog.kiosk

import android.Manifest
import android.app.AlarmManager
import android.app.PendingIntent
import android.app.admin.DevicePolicyManager
import android.app.admin.SystemUpdatePolicy
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Build
import android.os.UserManager
import android.util.Log

/**
 * The lock is Android's own (P-144 D2): the app is the Device Owner, the
 * lock-task package and the persistent HOME. Applied on every start, idempotently;
 * a call the device refuses is logged and the rest still apply.
 */
object Policies {
    private const val TAG = "PrometheyaKiosk"

    val RESTRICTIONS = listOf(
        UserManager.DISALLOW_SAFE_BOOT,
        UserManager.DISALLOW_ADD_USER,
        UserManager.DISALLOW_MOUNT_PHYSICAL_MEDIA,
        UserManager.DISALLOW_USB_FILE_TRANSFER,
        UserManager.DISALLOW_INSTALL_UNKNOWN_SOURCES,
    )

    /** System updates install only in the night window, 22:00-05:00. */
    private const val UPDATE_FROM_MIN = 22 * 60
    private const val UPDATE_TO_MIN = 5 * 60

    fun admin(context: Context) = ComponentName(context, AdminReceiver::class.java)

    fun dpm(context: Context): DevicePolicyManager = context.getSystemService(DevicePolicyManager::class.java)

    fun isOwner(context: Context): Boolean = dpm(context).isDeviceOwnerApp(context.packageName)

    fun apply(context: Context) {
        if (!isOwner(context)) return
        val dpm = dpm(context)
        val admin = admin(context)
        val pkg = context.packageName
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
        for (restriction in RESTRICTIONS) step(restriction) { dpm.addUserRestriction(admin, restriction) }
        // A release build closes adb; the bench's debug build keeps it open.
        if (BuildConfig.DEBUG) {
            step("debugging open") { dpm.clearUserRestriction(admin, UserManager.DISALLOW_DEBUGGING_FEATURES) }
        } else {
            step("debugging closed") { dpm.addUserRestriction(admin, UserManager.DISALLOW_DEBUGGING_FEATURES) }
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
 * The way out -- three doors (P-144 D9). The first and the third are opened from
 * the site through the bridge (`unlock`, `retire`); the second is the offline
 * card's PIN, for the day the server cannot be reached at all.
 */
object Doors {
    const val ACTION_RELOCK = "ua.net.svarog.kiosk.RELOCK"
    const val MAX_UNLOCK_MINUTES = 10L

    /** Drops the lock for [minutes] (≤ 10) and relocks by itself. */
    fun unlock(context: Context, minutes: Long): Long {
        val until = System.currentTimeMillis() + minutes.coerceIn(1, MAX_UNLOCK_MINUTES) * 60_000
        Kiosk.store.unlockedUntilMs = until
        Kiosk.activity?.leaveLockTask()
        if (Policies.isOwner(context)) {
            Policies.step("status bar open") { Policies.dpm(context).setStatusBarDisabled(Policies.admin(context), false) }
        }
        val am = context.getSystemService(AlarmManager::class.java)
        exact(am, until, relockIntent(context))
        return until
    }

    /** The second door: Wi-Fi settings for ten minutes after the PIN. */
    fun openWifi(context: Context) {
        unlock(context, MAX_UNLOCK_MINUTES)
        context.startActivity(
            Intent(android.provider.Settings.ACTION_WIFI_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    fun relock(context: Context) {
        Kiosk.store.unlockedUntilMs = 0
        if (Policies.isOwner(context)) {
            Policies.step("status bar closed") { Policies.dpm(context).setStatusBarDisabled(Policies.admin(context), true) }
        }
        context.startActivity(
            Intent(context, KioskActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT)
                .setAction(ACTION_RELOCK),
        )
    }

    /**
     * «Зняти кіоск»: the shell gives up Device Owner, so a tablet can be retired
     * -- and the fleet rescued if the signing key is ever lost -- without a
     * factory reset. Asked twice on the site; the bridge wants `{confirm: true}`.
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
        for (r in Policies.RESTRICTIONS + UserManager.DISALLOW_DEBUGGING_FEATURES) {
            Policies.step("clear $r") { dpm.clearUserRestriction(admin, r) }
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

    fun exact(am: AlarmManager, atMs: Long, pi: PendingIntent) {
        if (Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) {
            am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMs, pi)
        } else {
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMs, pi)
        }
    }
}
