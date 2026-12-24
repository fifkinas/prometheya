package ua.net.svarog.kiosk.core

/**
 * What only the Device Owner may do, one thin method per Android call, so the
 * order of the calls is tested on the JVM (`OwnerActsTest`). The app answers it
 * with `DevicePolicyManager` (`OwnerCalls.kt`), where a call the device refuses
 * is logged and the rest still run.
 */
interface OwnerActs {
    fun isOwner(): Boolean

    /** «Зняти кіоск» has begun and is not finished; kept across a kill and a reboot. */
    var retiring: Boolean

    /** Grants one runtime permission of our own, or hands it back to its default state. Returns whether it is held after it. */
    fun setPermission(permission: String, granted: Boolean): Boolean

    /** Android 13+: Android takes [permissions] from us once our process has ended. */
    fun revokeOnKill(permissions: List<String>)

    fun switchLocation(on: Boolean)

    fun setRestriction(restriction: String, on: Boolean)

    /** Every activity that can be HOME, ours among them. */
    fun homeApps(): List<HomeApp>

    /** The package the Home button leads to now; null when Android would ask. */
    fun currentHome(): String?

    /** Makes [app] the persistent HOME. */
    fun preferHome(app: HomeApp)

    /** Android remembers a named HOME (its HOME role) a moment after [preferHome]; waits, briefly, until that is not us. */
    fun awaitHomeLeft()

    /** Drops the persistent HOME that names [pkg], if there is one. */
    fun forgetHome(pkg: String)

    /** The lock task, the status bar, the keyguard, accessibility, the reset token, the update window: all as before the shell. */
    fun openDevice()

    fun giveUpOwnership()
}

data class HomeApp(val pkg: String, val activity: String, val priority: Int, val system: Boolean)

/**
 * «Т-17a» (P-234 D1): the location permission the access point's id needs. Below
 * targetSdk 35 a refused grant throws nothing, and Android 16 even answers it with
 * success, so what counts is what is held afterwards: here for the log, and in
 * `ap.grant` for the site (A5).
 */
object PlaceGrant {
    const val FINE = "android.permission.ACCESS_FINE_LOCATION"
    const val COARSE = "android.permission.ACCESS_COARSE_LOCATION"
    val PERMISSIONS: List<String> = listOf(COARSE, FINE)

    /** Grants both and switches location on. Returns the permissions still not held. */
    fun take(sdk: Int, acts: OwnerActs): List<String> {
        if (sdk < WifiPlace.SINCE_SDK) return emptyList()
        val refused = PERMISSIONS.filterNot { acts.setPermission(it, granted = true) }
        acts.switchLocation(true)
        return refused
    }
}

/**
 * «Т-14f»: who the Home button belongs to. The shell is the persistent HOME from
 * the enrolment to «Зняти кіоск», door 1's window included: a window that gave the
 * preference away left a rebooted tablet on the launcher until `BOOT_COMPLETED`.
 * In the window the activity hands the Home button on to [launcher] by itself
 * (`KioskActivity.passHomeOn`); only the retire names the launcher to Android.
 */
object HomeDoor {
    /** The system's launchers: never ours, never an installed app, never the boot-time stand-in (priority below 0). */
    private fun launchers(apps: List<HomeApp>, ours: String): List<HomeApp> =
        apps.filter { it.pkg != ours && it.system && it.priority >= 0 }

    fun launcher(apps: List<HomeApp>, ours: String): HomeApp? = launchers(apps, ours).maxByOrNull { it.priority }

    /**
     * The retire's first half: ours is dropped, and where Android then still leads Home to
     * the shell, or would ask, the system's launcher is named instead. A tablet with no
     * launcher keeps ours; one with two keeps the one Android leads to.
     */
    internal fun handOver(ours: HomeApp, acts: OwnerActs) {
        val apps = acts.homeApps()
        val launcher = launcher(apps, ours.pkg) ?: return
        acts.forgetHome(ours.pkg)
        if (launchers(apps, ours.pkg).none { it.pkg == acts.currentHome() }) acts.preferHome(launcher)
    }

    /**
     * Every start of the shell. What a «Зняти кіоск» before a new enrolment may have left
     * goes before ours is set: the launcher's outranks ours, and of two equal persistent
     * preferences Android obeys the older.
     */
    fun takeBack(ours: HomeApp, acts: OwnerActs) {
        for (pkg in others(ours, acts)) acts.forgetHome(pkg)
        acts.preferHome(ours)
    }

    /**
     * «Зняти кіоск»: Home leads to the launcher and no preference set by the shell is
     * left. The launcher's own goes only after Android has remembered it as HOME, or
     * Home would fall back to the shell.
     */
    fun release(ours: HomeApp, acts: OwnerActs) {
        handOver(ours, acts)
        acts.awaitHomeLeft()
        for (pkg in others(ours, acts) + ours.pkg) acts.forgetHome(pkg)
    }

    private fun others(ours: HomeApp, acts: OwnerActs): List<String> =
        acts.homeApps().map { it.pkg }.distinct() - ours.pkg
}

/**
 * What door 1's ten minutes change beside the lock task and the status bar: the
 * location settings can be opened (A9), so the person at the bench reaches
 * Google's own accuracy switch there. HOME stays the shell's ([HomeDoor]). The
 * end of the window switches location on again: somebody may have turned it off.
 */
object OpenWindow {
    fun begin(sdk: Int, acts: OwnerActs) {
        for (restriction in Restrictions.liftedInWindow(sdk)) acts.setRestriction(restriction, on = false)
    }

    fun end(sdk: Int, acts: OwnerActs) {
        if (sdk >= WifiPlace.SINCE_SDK) acts.switchLocation(true)
        for (restriction in Restrictions.liftedInWindow(sdk)) acts.setRestriction(restriction, on = true)
    }
}

/**
 * «Зняти кіоск» (P-154 D2.3, P-234 A2). The mark is written before the first step
 * and cleared after the last, so a shell that dies in between finishes the retire
 * at its next start and applies nothing. Every step may run twice.
 *
 * The location permission is handed back to its default state and never denied
 * here: Android ends the process of an app whose granted permission is taken
 * away. After `revokeOnKill` Android takes it, and ends the process, once nothing
 * of the shell runs in front: the app stops its service at the end of the retire.
 */
object Retire {
    fun run(sdk: Int, ours: HomeApp, acts: OwnerActs) {
        acts.retiring = true
        acts.openDevice()
        HomeDoor.release(ours, acts)
        val holdsPlace = sdk >= WifiPlace.SINCE_SDK
        if (holdsPlace) acts.switchLocation(false)
        for (restriction in Restrictions.everything(sdk)) acts.setRestriction(restriction, on = false)
        if (holdsPlace) {
            for (permission in PlaceGrant.PERMISSIONS) acts.setPermission(permission, granted = false)
            acts.revokeOnKill(PlaceGrant.PERMISSIONS)
        }
        acts.giveUpOwnership()
        // An ownership Android would not take back leaves the mark: the next start tries again.
        if (!acts.isOwner()) acts.retiring = false
    }

    /** Asked first by every start of the shell. True: a retire was under way, apply nothing. */
    fun finish(sdk: Int, ours: HomeApp, acts: OwnerActs): Boolean {
        if (!acts.retiring) return false
        if (acts.isOwner()) run(sdk, ours, acts) else acts.retiring = false
        return true
    }
}
