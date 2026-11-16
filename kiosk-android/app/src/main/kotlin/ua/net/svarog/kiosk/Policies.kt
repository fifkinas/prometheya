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
import android.os.SystemClock
import android.os.UserManager
import android.provider.Settings
import android.util.Log
import ua.net.svarog.kiosk.core.UnlockWindow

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
        step("lock task packages") { dpm.setLockTaskPackages(admin, lockTaskPackages(context)) }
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

    /** Ours alone -- and, while door 2's window is open, the Settings package beside it. */
    fun lockTaskPackages(context: Context): Array<String> {
        val settings = Kiosk.store.wifiPackage
        return if (settings != null && Kiosk.openDoor() == UnlockWindow.Kind.WIFI) {
            arrayOf(context.packageName, settings)
        } else {
            arrayOf(context.packageName)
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
    const val MAX_UNLOCK_MINUTES = UnlockWindow.MAX_MINUTES
    private const val SETTINGS_FALLBACK = "com.android.settings"

    /**
     * Door 1: drops the lock for [minutes] (≤ 10) and relocks by itself. The
     * deadline is on the boot clock, so moving the date neither stretches nor
     * cuts it, and a reboot inside the window ends it. Returns the end in wall
     * time, for the page.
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
     * Door 2, after the offline PIN: the Wi-Fi settings for ten minutes and
     * nothing else of the tablet. The lock task stays; the Settings package
     * joins it for the window, the status bar stays off (no shade, no way
     * round the panel), and the relock takes Settings out again.
     */
    fun openWifi(context: Context) {
        val intent = wifiIntent()
        val settings = context.packageManager.resolveActivity(intent, 0)?.activityInfo?.packageName
            ?: SETTINGS_FALLBACK
        val now = SystemClock.elapsedRealtime()
        val window = UnlockWindow.open(UnlockWindow.Kind.WIFI, MAX_UNLOCK_MINUTES, now, Kiosk.boot)
        Kiosk.store.wifiPackage = settings
        Kiosk.store.window = window
        if (Policies.isOwner(context)) {
            val dpm = Policies.dpm(context)
            val admin = Policies.admin(context)
            Policies.step("lock task packages + settings") {
                dpm.setLockTaskPackages(admin, Policies.lockTaskPackages(context))
            }
            Policies.step("status bar stays closed") { dpm.setStatusBarDisabled(admin, true) }
            // «Т-14b»: the panel's «more» still leads into the rest of Settings for the window --
            // Reset, Accounts, Date & time, Accessibility. Closing them is DISALLOW_FACTORY_RESET,
            // DISALLOW_CONFIG_DATE_TIME, DISALLOW_MODIFY_ACCOUNTS and an empty
            // setPermittedAccessibilityServices: an amendment of D2's list, which is Fable's call.
        }
        armRelock(context, window.deadlineElapsedMs)
        context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    /** The Wi-Fi panel from Android 10; below it the plain Wi-Fi page, under the same allowlist. */
    private fun wifiIntent(): Intent = if (Build.VERSION.SDK_INT >= 29) {
        Intent(Settings.Panel.ACTION_WIFI)
    } else {
        Intent(Settings.ACTION_WIFI_SETTINGS)
    }

    /**
     * Ends any window without bringing the page forward: the allowlist back to
     * ours alone, the status bar off. A boot calls it before anything else.
     */
    fun closeWindow(context: Context) {
        Kiosk.store.window = UnlockWindow.CLOSED
        Kiosk.store.wifiPackage = null
        if (Policies.isOwner(context)) {
            val dpm = Policies.dpm(context)
            val admin = Policies.admin(context)
            Policies.step("lock task packages restored") { dpm.setLockTaskPackages(admin, arrayOf(context.packageName)) }
            Policies.step("status bar closed") { dpm.setStatusBarDisabled(admin, true) }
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
