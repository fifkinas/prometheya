package ua.net.svarog.kiosk

import android.app.admin.DevicePolicyManager
import android.app.role.RoleManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.os.Build
import android.os.SystemClock
import android.util.Log
import ua.net.svarog.kiosk.core.HomeApp
import ua.net.svarog.kiosk.core.OwnerActs

/**
 * [OwnerActs] by `DevicePolicyManager`: one Android call each, a refusal logged
 * and the next step still run. The order of the calls is `core/OwnerActs.kt`'s.
 */
class OwnerCalls(private val context: Context) : OwnerActs {
    private val dpm: DevicePolicyManager = Policies.dpm(context)
    private val admin: ComponentName = Policies.admin(context)
    private val pkg: String = context.packageName

    override fun isOwner(): Boolean = Policies.isOwner(context)

    override var retiring: Boolean
        get() = LockedStore(context).retiring
        set(value) {
            LockedStore(context).retiring = value
        }

    override fun setPermission(permission: String, granted: Boolean): Boolean {
        val state = if (granted) {
            DevicePolicyManager.PERMISSION_GRANT_STATE_GRANTED
        } else {
            DevicePolicyManager.PERMISSION_GRANT_STATE_DEFAULT
        }
        Policies.step(permission) {
            if (!dpm.setPermissionGrantState(admin, pkg, permission, state)) Log.w(TAG, "$permission: Android said no")
        }
        return context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED
    }

    override fun revokeOnKill(permissions: List<String>) {
        if (Build.VERSION.SDK_INT >= 33) {
            Policies.step("location permission off at the process's end") { context.revokeSelfPermissionsOnKill(permissions) }
        }
    }

    override fun switchLocation(on: Boolean) {
        if (Build.VERSION.SDK_INT >= 30) {
            Policies.step("location switch ${if (on) "on" else "off"}") { dpm.setLocationEnabled(admin, on) }
        }
    }

    override fun setRestriction(restriction: String, on: Boolean) {
        if (on) {
            Policies.step(restriction) { dpm.addUserRestriction(admin, restriction) }
        } else {
            Policies.step("clear $restriction") { dpm.clearUserRestriction(admin, restriction) }
        }
    }

    // The manifest's <queries> names HOME, or Android 11+ would show us nobody but ourselves.
    @Suppress("DEPRECATION")
    override fun homeApps(): List<HomeApp> =
        context.packageManager.queryIntentActivities(HOME, PackageManager.MATCH_DEFAULT_ONLY).map {
            HomeApp(
                pkg = it.activityInfo.packageName,
                activity = it.activityInfo.name,
                priority = it.priority,
                system = (it.activityInfo.applicationInfo.flags and ApplicationInfo.FLAG_SYSTEM) != 0,
            )
        }

    /** «android» is the chooser: nobody is HOME by itself. */
    @Suppress("DEPRECATION")
    override fun currentHome(): String? =
        context.packageManager.resolveActivity(HOME, PackageManager.MATCH_DEFAULT_ONLY)
            ?.activityInfo?.packageName?.takeIf { it != "android" }

    /**
     * Ours at every start, the launcher's only in «Зняти кіоск». Android 14 adds one more
     * copy of a preference at every boot and drops one copy at a time (fixed in Android 15),
     * so there ours outlives [forgetHome]. The launcher's
     * therefore outranks ours, and its one more action makes it a filter of its own:
     * dropping it never takes a copy of ours instead.
     */
    override fun preferHome(app: HomeApp) {
        val home = IntentFilter(Intent.ACTION_MAIN).apply {
            addCategory(Intent.CATEGORY_HOME)
            addCategory(Intent.CATEGORY_DEFAULT)
            if (app.pkg != pkg) {
                addAction(ACTION_LAUNCHER_FIRST)
                priority = 1
            }
        }
        Policies.step("persistent HOME ${app.pkg}") {
            dpm.addPersistentPreferredActivity(admin, home, ComponentName(app.pkg, app.activity))
        }
        Log.i(TAG, "HOME: ${app.pkg}")
    }

    override fun awaitHomeLeft() {
        if (Build.VERSION.SDK_INT < 29) return
        val roles = context.getSystemService(RoleManager::class.java) ?: return
        val until = SystemClock.elapsedRealtime() + HOME_ROLE_MS
        while (roles.isRoleHeld(RoleManager.ROLE_HOME) && SystemClock.elapsedRealtime() < until) SystemClock.sleep(50)
        Log.i(TAG, "the HOME role is still ours: ${roles.isRoleHeld(RoleManager.ROLE_HOME)}")
    }

    override fun forgetHome(pkg: String) {
        Policies.step("HOME $pkg cleared") { dpm.clearPackagePersistentPreferredActivities(admin, pkg) }
    }

    override fun openDevice() {
        Kiosk.activity?.leaveLockTask()
        Policies.step("lock task packages cleared") { dpm.setLockTaskPackages(admin, emptyArray()) }
        Policies.step("status bar") { dpm.setStatusBarDisabled(admin, false) }
        Policies.step("keyguard") { dpm.setKeyguardDisabled(admin, false) }
        Policies.step("accessibility services") { dpm.setPermittedAccessibilityServices(admin, null) }
        Policies.step("reset token") {
            dpm.clearResetPasswordToken(admin)
            LockedStore(context).resetToken = null
        }
        Policies.step("system updates") { dpm.setSystemUpdatePolicy(admin, null) }
    }

    @Suppress("DEPRECATION")
    override fun giveUpOwnership() {
        Policies.step("device owner") { dpm.clearDeviceOwnerApp(pkg) }
    }

    companion object {
        private const val TAG = "PrometheyaKiosk"

        /** The longest wait for the HOME role; the main thread stands meanwhile, once in a tablet's life. */
        private const val HOME_ROLE_MS = 2_000L
        private const val ACTION_LAUNCHER_FIRST = "ua.net.svarog.kiosk.LAUNCHER_FIRST"
        private val HOME = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)

        fun ours(context: Context) = HomeApp(context.packageName, KioskActivity::class.java.name, 0, system = false)
    }
}
